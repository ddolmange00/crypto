"""라운드 넘버 그리드 = 마크의 십진 척도가 만드는 canonical 좌표 (ROUND 계보 생산자, 2026-08-03).

## 왜 (외부 실증)

라운드 넘버는 **주문이 실제로 쌓이는 자리**다. Osler(2000, *Support for Resistance*; 2003,
*Currency Orders and Exchange Rate Dynamics*)는 딜러의 실주문 원장에서 지정가(익절)가 00 에,
스톱이 00 **바로 너머**에 군집한다는 것을 보였다 — 그래서 라운드 좌표 근처에서 되돌림과 가속이
모두 관측된다. 암호자산에서도 같은 편향이 확인된다: Urquhart(2017, *Price Clustering in Bitcoin*)
는 BTC 종가의 10% 이상이 00 으로 끝난다고 보고한다(균등이면 1%).

## 이 계보가 **아닌** 것 (설계 확정 = 01_flow_V3/02_levels/CODEX_DESIGN.md §50)

이 모듈은 ``Level`` 을 만들지 않는다. 산출은 ``RoundLevelFact`` 뿐이며 책의 **별도 파티션**
(``LevelBook.round_levels``)에만 실린다. 이유는 소비 표면의 비대칭이다: ``supports/resistances``
는 kind 를 **안 거르는** 무기 blueprint/detector 와 시나리오 materializer 가 직접 순회하므로,
거기에 산술 좌표를 실으면 TP 앵커·배리어·무효화가 곧바로 무결정으로 그것을 문다. 설계는 이
계보를 ``D02_07_QUERY_CONTEXT_ONLY`` 로 못박았다 — persistent major 승격 금지, candidate/merge/
confluence 멤버 금지. 그래서 ``LevelKind`` 의 ``ROUND`` 슬롯도 **여기서 참조하지 않는다**: 그
enum 을 쓰는 순간 이 계보는 ``Level`` 이 되고, 책의 kind 유니버스 계약
(``tests/auto_trade/structure/test_architecture.py``)이 요구하는 무기 전수 재판정 없이 S/R 표면에
닿을 수 있는 경로가 열린다. 그 슬롯은 **미래의 승격용**으로 비워 둔다 — 승격은 백테스트 근거와
소비 표 재판정을 거친 별도 슬라이스의 일이다.

## 그리드 규칙 (심볼별 파라미터 0개)

``unit = 10^k``, 단 ``mark_price / 10^k ∈ [10, 100)``. 즉 마크가 속한 십진 decade 의 1/10 이 격자
간격이다 — 63,000 이면 1,000 · 1,800 이면 100 · 0.36 이면 0.01. 십진 군집 실증이 말하는 "뒷자리
0" 을 그대로 옮긴 결정론적 환산이며, 심볼표도 튜닝 다이얼도 만들지 않는다.

  * **tier 1** = ``unit`` 의 배수, **tier 2** = ``unit × 10`` 의 배수. 뒷자리 0 이 많을수록 군집이
    강하다는 것이 위 실증의 형태이므로, 강도 스칼라를 발명하는 대신 **셀 수 있는 사실**(어느 십진
    자리에서 떨어지는가)만 발행한다. ``base_strength`` 류 가중은 이 슬라이스의 범위 밖이다.
  * **척도 창(scale window)** = ``[10·unit, 100·unit]``. 이 밖의 좌표는 **다른 척도 계급**에
    속한다(0.09 에서의 국소 unit 은 0.001, 120,000 에서는 10,000). 마크의 recipe 가 주장하지 않는
    좌표이므로 발행하지 않으며, 부수적으로 좌표 수가 91 개로 상한된다(무한 grid 금지 = §50).
    상단 경계 ``100·unit`` 은 포함한다 — decade 경계는 그 구간에서 가장 "라운드한" 좌표다.
  * **관측 도메인** = 호출부가 넘긴 ``[domain_lo, domain_hi]``(책에서는 관측된 캔들의 최저/최고).
    도메인 밖 좌표는 발행하지 않는다(§50 "canonical coordinates within observed domain").

## 정직 표기 (알려진 한계)

  * §50 은 척도를 **instrument price-scale publication ref** 에서 받으라고 한다. 그런 authoritative
    ref 가 아직 없어 마크의 decade 를 대역으로 쓴다 — 마크가 그 상품의 decade 안에 있는 한 두 값은
    일치하고, 어긋나는 경우는 가격이 한 decade 를 넘어간 때(= 척도 계급이 실제로 바뀐 때)뿐이다.
    따라서 결정론은 **입력 마크 기준**이다: 같은 (mark, domain) 은 언제나 byte-identical 좌표를
    내고, 마크가 decade 를 넘어가면 격자가 한 자리 옮겨간다.
  * §50 은 좌표를 tick 도메인에 exact snap 하라고 한다. 권위 있는 instrument tick ref 가 아직 없고
    ``LevelConfig.tick_size`` 는 inert dial 이라 여기서 소비하지 않는다(그것을 geometry 에 쓰는 것은
    fingerprint 계약을 건드리는 별도 결정이다). 대신 좌표를 **정수 경로**로 계산해 십진수의 최근접
    double 을 낸다(``35/100 = 0.35``; ``35 * 0.01 = 0.35000000000000003`` 은 쓰지 않는다).
  * 마크 대비 거리(``distance_fraction``)는 **담지 않는다**. 마크는 §50 이 허용하는 query-time
    projection 입력이지 좌표 content 가 아니며, 거리는 소비 시점의 가격으로 계산하는 편이 항상 더
    정확하다(책 조립 시점의 마크로 굳히면 tick 마다 낡는다).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Tuple

#: 척도 창 = 마크가 속한 decade. ``mark/unit ∈ [10, 100)`` 이라는 환산 규칙 자체이지 다이얼이 아니다.
_SCALE_WINDOW_LOW_MULTIPLE = 10
_SCALE_WINDOW_HIGH_MULTIPLE = 100
#: tier 2 = ``unit × 10`` 의 배수 (십진 자리 하나 위). 위 환산과 같은 십진 recipe 의 일부다.
_TIER_TWO_STRIDE = 10


def _positive_finite(value: float, name: str) -> float:
    """``levels/models._finite`` 미러 + 양수 요구 (models 를 import 하면 순환이 된다)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{name} must be a real number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be finite")
    if numeric <= 0:
        raise ValueError(f"{name} must be positive")
    return numeric


@dataclass(frozen=True)
class RoundLevelFact:
    """관측 도메인 안의 라운드 좌표 하나 — 산술 사실이지 구조 레벨(``Level``)이 아니다."""

    #: 격자 좌표. ``unit`` 의 정수배이며 정수 경로로 계산된 십진수의 최근접 double.
    price: float
    #: 격자 간격 = 마크의 십진 척도(scale class). 같은 책의 모든 좌표가 공유한다.
    unit: float
    #: 1 = ``unit`` 의 배수 · 2 = ``unit × 10`` 의 배수(뒷자리 0 이 하나 더 많다).
    tier: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "price", _positive_finite(self.price, "price"))
        object.__setattr__(self, "unit", _positive_finite(self.unit, "unit"))
        if isinstance(self.tier, bool) or not isinstance(self.tier, int) or self.tier not in (1, 2):
            raise ValueError("tier must be 1 or 2")


def _decimal_power(exponent: int) -> float:
    """``10^exponent`` — 정수 경로(지수 >= 0)와 단일 나눗셈(지수 < 0). 표현 불가면 fail-closed."""
    if exponent >= 0:
        try:
            return float(10 ** exponent)
        except OverflowError:
            return math.inf
    try:
        return 1.0 / float(10 ** -exponent)
    except OverflowError:
        return 0.0


def _scale(mark_price: float) -> Tuple[int, float]:
    """마크의 십진 척도 ``(exponent, unit)``. ``mark/unit ∈ [10, 100)`` 을 직접 검증해 확정한다.

    ``log10`` 은 decade 경계에서 1 ULP 어긋날 수 있으므로 그 값을 믿지 않고 **후보 세 개**(±1)를
    불변식으로 걸러 낸다. 조건을 만족하는 지수는 정의상 유일하므로 순서는 결과에 영향이 없다.
    """
    seed = int(math.floor(math.log10(mark_price))) - 1
    for exponent in (seed, seed + 1, seed - 1):
        unit = _decimal_power(exponent)
        if not math.isfinite(unit) or unit <= 0:
            continue
        multiple = mark_price / unit
        if _SCALE_WINDOW_LOW_MULTIPLE <= multiple < _SCALE_WINDOW_HIGH_MULTIPLE:
            return exponent, unit
    raise ValueError("mark_price has no representable decimal scale")


def _grid_price(multiple: int, exponent: int) -> float:
    """``multiple × 10^exponent`` — 십진수의 최근접 double(부동소수 누적 표류 없음)."""
    if exponent >= 0:
        return float(multiple * 10 ** exponent)
    return multiple / 10 ** -exponent


def build_round_levels(
    mark_price: float, domain_lo: float, domain_hi: float
) -> Tuple[RoundLevelFact, ...]:
    """관측 도메인 안의 라운드 좌표 (가격 오름차순). 빈 튜플 = 이 도메인엔 좌표가 없다.

    ``mark_price`` 는 격자의 **척도**만 정한다(§50 의 query-time projection). 도메인은 호출부가
    실제로 관측한 가격 범위여야 한다 — 마크 주변 N 개를 임의로 뽑는 무한 grid 는 설계가 금지한다.

    깨진 입력 계약(비유한·비양수 마크, 뒤집힌/비양수 도메인)에는 ``ValueError`` 를 던진다. 그것은
    시장 상태가 아니라 호출자 버그이기 때문이다(``levels/swing.build_swing_levels`` 와 같은 규율).
    """
    mark = _positive_finite(mark_price, "mark_price")
    low = _positive_finite(domain_lo, "observed domain low")
    high = _positive_finite(domain_hi, "observed domain high")
    if high < low:
        raise ValueError("observed domain must satisfy 0 < lo <= hi")

    exponent, unit = _scale(mark)
    window_low = max(low, _SCALE_WINDOW_LOW_MULTIPLE * unit)
    window_high = min(high, _SCALE_WINDOW_HIGH_MULTIPLE * unit)
    if window_low > window_high:
        return ()

    first = max(_SCALE_WINDOW_LOW_MULTIPLE, int(math.floor(window_low / unit)))
    last = min(_SCALE_WINDOW_HIGH_MULTIPLE, int(math.ceil(window_high / unit)))
    facts: List[RoundLevelFact] = []
    for multiple in range(first, last + 1):
        # 포함 판정은 나눗셈 몫이 아니라 **재구성한 좌표**로 한다: ``window_low / unit`` 의 1 ULP
        # 표류가 경계 좌표 하나를 삼키거나 도메인 밖 좌표를 들이는 것을 막는다.
        price = _grid_price(multiple, exponent)
        if not (low <= price <= high):
            continue
        facts.append(
            RoundLevelFact(
                price=price,
                unit=unit,
                tier=2 if multiple % _TIER_TWO_STRIDE == 0 else 1,
            )
        )
    return tuple(facts)


__all__ = ["RoundLevelFact", "build_round_levels"]
