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
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional, Tuple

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


def _taker(*reasons: str) -> EntryExecutionPlan:
    return EntryExecutionPlan(EntryExecutionRoute.TAKER, None, None, tuple(reasons))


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
) -> EntryExecutionPlan:
    """선언 + freshest quote + 잔여 TTL → 집행 계획 (pure, 전략 ID 무관).

    분기표(설계 §④ 선택 기준의 기계화 — 케이스 열거가 곧 테스트 목록이다):

    1. ``AGGRESSIVE_REQUIRED`` → TAKER. 무조건·최우선 — 현행 거동 byte-identical 의 근거.
    2. quote 가 퇴화(비유한/비양수/crossed) → TAKER (fail-closed to 현행 거동).
    3. 잔여 intent TTL ≤ passive 예산 → TAKER ("short TTL → taker", 설계 RED 목록).
    4. 스프레드(bps) < 최소 스프레드 게이트 → TAKER (절감 무의미).
    5. post-only join 가격(같은 편 최우선 호가를 entry band 로 클램프)이 반대편 호가를
       교차 → TAKER ("crossed post-only → passive 금지").
    6. 그 외 → PASSIVE_THEN_TAKER(join 가격 + 예산).

    join 가격 = LONG 은 ``max(bid, band.low)``, SHORT 는 ``min(ask, band.high)`` — 같은 편
    최우선 호가에 참여하되 "가격이 이 밴드로 와야 유효"라는 04 논지의 밴드를 벗어나지
    않는다. 밴드 중앙(mid in band)은 호출자(entry tick 의 BAND_DRIFTED 게이트)가 이미
    보장하므로, 여기서 교차(5)는 퇴화 밴드/호가에서만 성립한다.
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
    if side is Side.LONG:
        limit_price = max(bid_price, entry_band.low)
        crossed = limit_price >= ask_price
    else:
        limit_price = min(ask_price, entry_band.high)
        crossed = limit_price <= bid_price
    if crossed:
        return _taker("post_only_would_cross")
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
    )


__all__ = [
    "DEFAULT_PASSIVE_MAX_WAIT_SECONDS",
    "DEFAULT_PASSIVE_MIN_SPREAD_BPS",
    "EntryExecutionPlan",
    "EntryExecutionRoute",
    "resolve_entry_execution",
]
