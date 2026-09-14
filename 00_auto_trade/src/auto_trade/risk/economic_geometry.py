"""하나의 경제적 거래를 가리키는 공통 기하 계약 (S03, 2026-09-08).

04 계획 · 05 대기 · 06 승인 · 07 체결 · ADD 레인이 **같은 거래**를 가리키게 만드는 값 계약이다.
진입가 · 구조 무효화 · 스톱 후보 · 목표 · 수량 · 전체 비용 · R 분모 · 판정 사유를 한 계산이
산출하므로, 한 층이 통과시킨 좌표를 다른 층이 다른 자로 재는 이원화가 구조적으로 불가능하다.

## 이 모듈이 생긴 이유 — 확정 불일치 2건 (01_flow_V3/06_risk/research.md S03 사전 지도)

**(a) 승인 좌표와 판정 좌표의 분리.** 06 은 보상/리스크를 ``max(밴드 손실측 끝, reference +
집행 tail)`` 앵커로 판정한 뒤, **57 줄 아래에서** 승인 시점 호가(``sizing_reference``)로 사이징
좌표를 옮겼다. 재현: 밴드 [99,101] · ref 100 · 무효화 97 · 목표 106 · 호가 103 → 판정 RR
(106-101)/(101-97) = 1.25 로 승인, 실제 승인 좌표에서의 RR 은 (106-103)/(103-97) = 0.50.
좌표가 목표를 지나쳐도(103 → 105.9) 판정은 여전히 101 앵커라 **확정 손실 거래가 승인**됐다.
여기서는 사이징 좌표를 **먼저** 확정하고 그 좌표에서 판정 앵커를 유도한다 — 판정 앵커는 승인
좌표보다 관대할 수 없다(단조).

**(b) R 분모의 이원화.** 집행 tail 은 ``spread/impact/gap`` 을 **생산자가 준 R** 로 나눈 무차원
수인데, 소비자는 그것을 자기 R(무장 스톱 거리)로 되곱해 가격으로 환산했다. 두 R 이 다르면
금액이 그 비율만큼 틀린다 — 재현: ref 100 · 무효화 99.8(논지 R 0.20) · 정책 스톱 1.00 →
tail 0.30R 의 정직한 금액은 0.060 인데 엔진은 0.300(**5 배**)으로 읽어 RR 1.358 짜리 진입을
0.923 으로 계산해 거부했다. 이제 ``ExecutionFeasibility.r_denominator_quote`` 가 생산 분모를
명시하고, 금액 환산은 **그 분모로만** 한다(``execution_cost_quote``) — 소비자의 R 이 무엇이든
같은 금액이 나온다. R 단위가 필요한 소비자(엣지 LCB)는 ``cost_tail_r_for`` 로 자기 분모에
환산한다.

## R 분모는 하나다 — ``risk_per_unit_quote`` (Codex REFUTE S1, 2026-09-08 검수)

첫 판은 비용을 **판정 앵커** 기준 R(``|adverse - stop|``)로 나누고 수량·승인 위험액은 **사이징
좌표** 기준 R(``|sizing - stop|``)로 잡았다. 두 자가 다르면 같은 거래의 비용이 두 값이 된다 —
반례(Codex): 진입 100 · 스톱 99 · tail 금액 0.5 → 판정 앵커 100.5 에서 비용은 0.333R 이지만
수량이 실제로 나눈 자로는 0.5R 이다. ``gross_lcb 0.4R`` 이면 전자는 **+0.067R 로 승인**, 후자는
**-0.1R 로 거부**다. 그래서 이 계약의 R 은 **수량이 실제로 나누는 그 거리 하나**다:

    ``risk_per_unit_quote = |sizing_entry - armed_stop|`` (= ``RiskGeometry.stop_distance_quote``)

비용·엣지 LCB 환산 · 수량 · 승인 위험액 · ADD 레인 · 04 arbiter 랭킹이 전부 이 자를 쓴다. 판정
앵커는 **보상 쪽 좌표**로만 남는다(보상은 불리한 체결가에서, 위험은 예산이 실제로 나눈 거리에서
— 둘 다 보수적인 방향이다).

## 스톱은 위험 비율이 정하지 않는다 (DESIGN_V2_REBUILD §15.4 R4)

구 구조는 ``stop_fraction = risk_fraction / target_notional_fraction`` — 즉 **위험 비율이 스톱을
결정**했다. 그것은 성장 최적 사이징(Kelly 계열)의 전제를 깬다: 스톱은 시장 구조가 정하고, 위험
비율은 그 스톱 위에서 수량을 정하는 자유 변수여야 한다. 그래서 여기서는 순서를 뒤집는다.

1. **스톱 후보 = 구조 무효화 ∧ 노이즈 완충**, 그 이상도 이하도 아니다. 그 좌표는 도면의
   ``InvalidationSpec.boundary`` 하나다 — 무기들은 이미 구조선에서 노이즈 완충만큼 물린 자리를
   boundary 로 싣고 ``noise_buffer`` 에 그 완충 폭을 기록한다(예:
   ``weapons/A5_htf_day_pullback/blueprint.py`` ``noise_buffer = abs(boundary - extreme)``).
   **비용으로 스톱을 넓히지 않는다**: 논지가 죽은 가격 너머까지 보호선을 미는 것은 "비싸니까 더
   오래 틀린 채로 있겠다"는 뜻이라 보호가 아니다.
2. 그 스톱에 대해 위험·명목·체결 비용을 **동시에** 푼다(수량 = 위험액 / 스톱 거리 → 명목가 →
   레버리지·증거금·heat 캡). 캡이 물리면 그것이 곧 공동 해이고, 캡에 눌려 먼지가 되면 기존
   ``size_below_economic_floor`` 가 잡는다.
3. 판정 — **유도된 배제 조건 하나**(임의 배수 0개):
   * ``net_reward <= 0`` — 목표에 정확히 도달해도 왕복 비용을 못 갚는다. "너무 좁은 목표"와
     "앵커가 목표까지 밀림"이 같은 산술로 잡힌다.
     **적용 범위(정직):** 이 부등식은 *단일 목표에서 전량 청산 · 비용이 정확 · 다른 양의
     현금흐름 없음* 모델에서만 배제 조건으로 유효하다. 이 계약은 TP1 의 **가까운 쪽 끝** 하나만
     읽으므로 청산 비중 · 후속 목표 · runner 분포는 **반영하지 않는다**(부분청산 거래 전체의
     필요조건으로 확대 금지 — Codex REFUTE 2). 역도 성립하지 않는다: ``net_reward > 0`` 은
     승률·꼬리·수량을 모르는 채로 양의 로그 성장을 보장하지 않는다.
   * 판정 앵커가 스톱을 관통 = 나눌 위험 다리가 없다(``adverse_entry_through_armed_stop``).
   * 무장 스톱이 손실 쪽이 아니다(``armed_stop_not_on_loss_side``) — 스톱이 진입가보다 유리한
     쪽에 있으면 그것은 스톱이 아니다.
4. ``cost_r`` 은 **기록값**이다(게이트 아님). 첫 판은 ``cost_r >= 1`` 을 "어떤 승률로도 못 이긴다"
   며 배제 조건으로 썼는데 그것은 **틀린 필요조건**이다 — Codex 반례: 고정 비용 0.10 · 스톱 거리
   0.05 · 목표 거리 1.00 이면 ``cost_r = 2`` 지만 순이익 +18R · 순손실 -3R 이라 승률 50%,
   r=0.01 에서 ``0.5·log(1.18) + 0.5·log(0.97) = +0.0675 > 0`` 이다. 비용을 스톱 거리 하나로
   재는 비율은 **분포의 부호를 결정하지 못한다**. 그래서 이 값은 census(옛 0.33 배수 대비 신규
   통과 계측)를 위해 기록만 하고 어떤 분기도 읽지 않는다.

**기대값 판정은 여기 없다.** RR·승률로 거래를 죽이는 것은 이 층의 일이 아니다(§15.4: 기대 로그
성장 최대화는 조건부 분포의 문제다) — 그 판정은 캘리브레이션 엣지 LCB
(``EdgeEstimate.net_lcb_after_execution_cost``)가 소유하고, 이 계약은 그것이 읽을 비용을 **정직한
분모로** 넘겨줄 뿐이다.

## 비용 모델 — 수수료 + 지연, 다리마다 자기 명목가로

왕복 비용은 수수료만이 아니다: 섀도우 체결은 **양 다리 모두**에 지연 슬리피지 λ 를 청구하고
(``execute.shadow.simulate_aggressive_fill`` · ``simulate_protective_triggers``) 수수료는 그
**지연이 적용된 체결 명목가**에 붙는다 — 즉 두 비용은 더해지는 것이 아니라 곱해진다. 그래서 이
계약은 ``RoundTripCostRates``(다리당 수수료 f · 다리당 지연 λ)를 먹고
``auto_trade.execution_costs`` 의 정확식을 그대로 부른다:

    LONG :  net = (1 - f)(1 - λ_out)·T - (1 + f)(1 + λ_in)·e
    SHORT:  net = (1 - f)(1 - λ_in)·e  - (1 + f)(1 + λ_out)·T

각 다리가 **자기 체결 명목가**에 자기 요율을 문다. 첫 판의 ``phi = f + λ`` 합산식은 곱항 ``f·λ``
를 버린 근사였고, 더 나쁘게는 **체결 후** 좌표에서 진입 λ 를 한 번 더 청구했다(체결가에 이미
실현돼 있다) — Codex REFUTE R2 항목 2 의 반례: LONG e_f 100.01 · T 100.125 는 합산식으로
**-0.005081**(거부)이지만 정직한 현금손익은 **+0.004925006** 이다. 체결 후 재검은
``RoundTripCostRates.entry_latency_realized=True`` 로 λ_in 을 0 으로 두어 이 이중 청구를 없앤다.

진입 쪽 book 비용(스프레드·impact·gap)은 가격 ``e``(판정 앵커)에 이미 들어 있으므로 여기 다시
더하지 않는다(비용 1 회 계상). **미반영(정직):** forward funding · 청산 비용 · 부분체결 상태는 이
계약에 없다(펀딩은 별도 엣지 LCB 에 존재한다 — ``EdgeEstimate.funding_r``).

## 옛 수치 계약은 기준값(baseline)으로만 남는다 (DESIGN_V2_REBUILD §15.2)

``min_reward_to_risk`` 1.2 · ``max_entry_cost_r`` 0.33 · ``max_fill_risk_drift`` 1.8 ·
``target_notional_fraction`` 역산 스톱은 **구속 조건이 아니다**(대표님 판정). 이 모듈은 그 값들로
:class:`BaselinePolicy` 비교 계산을 만들어 ``EconomicGeometry.baseline`` 에 싣되 **어떤 분기도
그것을 읽지 않는다** — 리포트에서 "옛 정책이었다면 어떻게 됐나"를 세기 위한 관측치다.

그 관측치는 **옛 구현의 충실한 재현**이어야 한다(quant REFUTE S2-1 / Codex 4): 첫 판은 새 앵커
(정직 tail + ``sizing_reference``)에 옛 스톱만 끼운 하이브리드라, 옛 정책이 실제로 거부한 거래를
"통과"로 기록했고(사전 지도 (b): 옛 RR 0.923 → 하이브리드 1.3585) ADD 레인에는 ENTRY 전용
게이트를 적용했다. 그래서 재현은 ``BaselineInputs`` 로 **레인과 그 레인의 옛 입력**(옛 위험 비율 ·
사다리 기준가 · passive 지정가)을 받아, 레인별 옛 게이트 집합만 평가한다. ``BaselineComparison``
은 자기가 무엇을 재현했는지(``lane`` · ``anchor`` · ``gates``)를 함께 싣는다 — 재현 범위를 모르는
census 는 숫자만 있고 뜻이 없다.

살아남는 역할은 **이름을 바꿔 명시**한다(조용한 재도입 금지):

* ``EntryGeometryPolicy.reclaim_region_span_mult`` — closed-reclaim 진입 허용영역의 원단 스팬.
  구 코드는 이 스팬을 ``max_fill_risk_drift`` 에서 빌려 썼기 때문에, 그 다이얼을 기준값으로
  강등하면 **진입 영역이 조용히 바뀐다**. 별도 이름으로 분리해 그 결합을 끊었다. 현재 기본값은
  강등된 다이얼과 같은 수치에서 출발한다(거동 연속성) — ``UNMEASURED CARRY-OVER`` 이며 reclaim
  확정 체결의 실현 위치 분포로 재보정한다. 등록 다이얼 = ``entry.reclaim_region_span_mult``.

**주의(강등의 실제 비용):** ``target_notional_fraction`` 역산 스톱이 사라지면서 스타일당 1.00% /
0.50% 였던 **스톱 폭 하한이 없어졌다**. 얇은 무효화를 선언하는 무기는 이제 훨씬 큰 명목가를
요구하게 되고, 그것을 잡는 것은 min-combine 의 명목·증거금·레버리지 캡과 ``min_size_fraction_of_intent``
먼지 바닥뿐이다(유도된 유효 하한 ≈ ``risk_fraction/8`` — 세션 결과
`pipeline/results/session_20260908_s03_economic_geometry.md` §7-3 의 실측 표). 이는 §15.2·§15.4 의 명시 지시에 따른 것이며,
라이브 영향은 **미측정**이다 — ``learn/risk_decisions`` 의 ``geometry_json`` census 가 그 측정
입력이다.

이 모듈은 ``strategy.models.Side`` 와 층 밖 값 계약 ``auto_trade.execution_costs`` 외에 어떤 층도
import 하지 않는다(순수 수치 계약). 비용 정확식이 이 모듈이 아니라 그 층 밖 모듈에 있는 이유는
**04 도 같은 산술을 불러야 하기 때문**이다 — ``scenario -> risk`` import 는 실측상 순환이므로
(``risk.__init__`` → ``risk.engine`` → ``entry.idempotency`` → ``entry.models`` →
``scenario.models``), 04 의 목표 하한과 06 의 배제 조건이 한 함수를 공유할 수 있는 자리는
층 밖뿐이다.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Tuple

from auto_trade.execution_costs import (
    RoundTripCostRates,
    net_reward_quote,
    round_trip_cost_quote,
)
from auto_trade.strategies.models import Side


#: 강등된 ``RiskLimits.max_fill_risk_drift`` 1.8 이 진입 허용영역에서 하던 역할만 분리한 값.
#: UNMEASURED CARRY-OVER: reclaim 확정 체결의 실현 위치 분포로 재보정한다.
DEFAULT_RECLAIM_REGION_SPAN_MULT: float = 1.8

#: 이 계약이 산출한 좌표의 정책 버전 — 승인 payload digest 와 09 원장이 함께 읽는다.
ECONOMIC_GEOMETRY_POLICY_VERSION = "economic-geometry-v1"


def _positive(value: float, name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")


def _non_negative(value: float, name: str) -> None:
    if isinstance(value, bool) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


class GeometryVerdict(str, Enum):
    """이 좌표에서 지금 거래가 가능한가.

    "가격이 아직 오지 않았다"(대기)는 여기 없다 — 그 판정은 05 진입 레인이 소유하고
    (``app/entry_execution`` 의 ``BAND_DRIFTED`` 보류 · ``entry.execution_policy.
    entry_region_verdict``), 06 이 소비되지 않는 보류를 낼 수 있으면 원장에 판정 없는 행이
    쌓인다. 첫 판의 ``WAIT`` 은 호출자가 없어 도달 불가였으므로 제거했다(safety REFUTE S3).
    """

    #: 지금 이 좌표로 진입 가능(06 의 나머지 min-combine 캡이 그 위에 얹힌다).
    FEASIBLE = "feasible"
    #: 이 좌표로는 경제가 성립하지 않는다 — 거부.
    INVALID = "invalid"


class BaselineLane(str, Enum):
    """옛 구현 재현의 대상 레인 — 레인마다 게이트 집합이 달랐다."""

    ENTRY = "entry"
    ADD = "add"
    #: 재현 대상이 아닌 호출(체결 시 실현 좌표 재해 등) — 옛 코드에 대응 게이트가 없다.
    NONE = "none"


@dataclass(frozen=True)
class EntryGeometryPolicy:
    """경제기하가 읽는 **기하 파라미터**(게이트 다이얼 아님).

    ``reclaim_region_span_mult`` 는 closed-reclaim 진입 허용영역의 원단을 정한다. 모듈 docstring 의
    "이름을 바꿔 명시" 항목이며, 강등된 ``max_fill_risk_drift`` 와 수치가 같은 것은 거동 연속성을
    위한 출발점이지 그 다이얼을 다시 읽는 것이 아니다. 등록 다이얼
    ``entry.reclaim_region_span_mult`` 로 composition root 가 주입한다.
    """

    reclaim_region_span_mult: float = DEFAULT_RECLAIM_REGION_SPAN_MULT

    def __post_init__(self) -> None:
        _positive(self.reclaim_region_span_mult, "reclaim_region_span_mult")


DEFAULT_ENTRY_GEOMETRY_POLICY = EntryGeometryPolicy()


@dataclass(frozen=True)
class BaselinePolicy:
    """옛 수치 계약 — **비교 기준 전용**(§15.2 로 구속 해제). 어떤 분기도 읽지 않는다.

    ``round_trip_fee_fraction`` 은 옛 게이트가 쓰던 **수수료만**의 비율이다(지연 λ 미포함) —
    재현이므로 새 비용 모델(fees + 2λ)로 바꾸지 않는다.
    """

    min_reward_to_risk: float = 1.2
    max_entry_cost_r: float = 0.33
    max_fill_risk_drift: float = 1.8
    target_notional_fraction: float = 1.0
    round_trip_fee_fraction: float = 0.001

    def __post_init__(self) -> None:
        for name in (
            "min_reward_to_risk",
            "max_entry_cost_r",
            "max_fill_risk_drift",
            "target_notional_fraction",
        ):
            _positive(getattr(self, name), name)
        _non_negative(self.round_trip_fee_fraction, "round_trip_fee_fraction")


DEFAULT_BASELINE_POLICY = BaselinePolicy()


@dataclass(frozen=True)
class BaselineInputs:
    """옛 구현을 재현하는 데 필요한 **그 레인의 옛 입력**.

    * ``risk_fraction`` — ENTRY 옛 레인이 ``edge_sizing`` 에서 받아 스톱 폭으로 역산하던 위험
      비율(``policy_stop_fraction = risk_fraction / target_notional_fraction``). ADD 레인에는
      없다(옛 ADD 는 스톱을 역산하지 않고 ``position.current_stop`` 을 썼다).
    * ``ladder_reference`` — ADD 사다리 rung 게이트의 기준가(LONG:
      ``min(ladder_entry_near_edge, position.entry_price)``). 없으면 그 게이트를 재현하지
      않는다(PYRAMID 는 사다리 끝이 없다).
    * ``passive_limit_price`` — ENTRY 옛 ``passive_limit_risk_drift_exceeded`` 게이트의 입력.
      TAKER 경로에는 없다.
    * ``approval_quote`` — 승인 시점 adverse 호가(``sizing_reference``). 옛 ENTRY 레인의 **사이징
      좌표**는 이 호가를 반영했고 그 좌표가 곧 passive drift 게이트의 **예산 분모**였다
      (Codex REFUTE R2 항목 6: ref 100 · 밴드 [99,101] · 스톱 97 · 호가 103.1 · passive 103 →
      옛 분모 ``103.1 − 97`` 이라 drift 0.9836 통과인데, 밴드 끝으로 나누면 1.5 라 거짓 거부가
      기록된다). 옛 **RR/비용 앵커**는 이 호가를 무시했으므로 여기에만 반영한다 — 그 구별이
      재현의 내용이다.
    """

    lane: BaselineLane = BaselineLane.NONE
    risk_fraction: Optional[float] = None
    ladder_reference: Optional[float] = None
    passive_limit_price: Optional[float] = None
    approval_quote: Optional[float] = None
    planned_add_reference: Optional[float] = None
    # ADD weight within LEG1 + ADD, i.e. f2 / (f1 + f2), not a sizing instruction.
    planned_add_frac: Optional[float] = None

    def __post_init__(self) -> None:
        if self.planned_add_reference is None and self.planned_add_frac is None:
            return
        if self.lane is not BaselineLane.ENTRY:
            raise ValueError("planned ADD comparison requires the ENTRY lane")
        for value in (self.planned_add_reference, self.planned_add_frac):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value <= 0):
                raise ValueError("planned ADD reference and fraction must be finite and positive")
        if self.planned_add_frac >= 1:
            raise ValueError("planned ADD fraction must leave a positive LEG1 weight")


_NO_BASELINE_INPUTS = BaselineInputs()


@dataclass(frozen=True)
class BaselineComparison:
    """옛 정책이 이 좌표에서 무엇을 했을지 — 리포트 전용 관측치.

    ``would_deny`` 는 구 게이트가 냈을 거부 사유들이고 ``gates`` 는 **실제로 평가한** 게이트
    집합이다(둘 다 없어야 "옛 정책도 통과"라고 읽을 수 있다 — 평가 자체를 못 한 게이트를
    통과로 세면 census 가 거짓이 된다). ``anchor``/``stop_price`` 는 옛 구현이 판정에 썼을 좌표다.
    값이 비어 있지 않아도 판정은 바뀌지 않는다(그것이 강등의 정의다) — 09 원장·데스크가 "옛 정책
    대비 몇 건이 새로 통과했나"를 셀 수 있게 하는 것이 유일한 목적이다.
    """

    lane: BaselineLane
    anchor: Optional[float]
    stop_price: Optional[float]
    #: 옛 ENTRY 레인의 역산 스톱 폭(``risk_fraction / target_notional_fraction``). ADD 레인은
    #: 스톱을 역산하지 않았으므로 0(해당 없음)이다.
    policy_stop_fraction: float
    reward_to_risk: Optional[float]
    entry_cost_r: Optional[float]
    gates: Tuple[str, ...]
    would_deny: Tuple[str, ...]
    leg1_reward_to_risk: Optional[float] = None
    campaign_rr: Optional[float] = None

    def as_payload(self) -> Mapping[str, object]:
        """09 원장(``learn/risk_decisions``)이 싣는 직렬화 가능한 요약."""
        return {
            "lane": self.lane.value,
            "anchor": self.anchor,
            "stop_price": self.stop_price,
            "policy_stop_fraction": self.policy_stop_fraction,
            "reward_to_risk": self.reward_to_risk,
            "entry_cost_r": self.entry_cost_r,
            "gates": list(self.gates),
            "would_deny": list(self.would_deny),
            **({"leg1_reward_to_risk": self.leg1_reward_to_risk,
                "campaign_rr": self.campaign_rr,
                "retired_policy_campaign_rr": self.reward_to_risk}
               if self.leg1_reward_to_risk is not None or self.campaign_rr is not None else {}),
        }


@dataclass(frozen=True)
class EconomicGeometry:
    """하나의 거래가 가리키는 가격·수량·비용·R 분모의 결속 (frozen, 단위 명시).

    단위: ``*_quote`` = 견적통화 금액(USDT) · ``*_fraction``/``*_rr``/``cost_r`` = 무차원 ·
    ``quantity`` = 기초자산 수량.
    """

    side: Side
    #: 04 가 선언한 진입 밴드의 기준가(quote).
    entry_reference: float
    band_low: float
    band_high: float
    #: 도면의 구조 무효화 경계(quote) — 08 의 논지 사망 판정이 소유하는 그 가격.
    invalidation_price: float
    #: 06 이 **수량을 잡는** 좌표(quote) = 밴드 손실측 끝 ∨ 승인 시점 adverse 호가.
    sizing_entry: float
    #: 보상을 **판정하는** 좌표(quote) = (sizing_entry + 현재 호가에서의 추가 체결비용) ∨
    #: (reference ± 집행 tail). 정의상 ``sizing_entry`` 보다 관대할 수 없다 — (a) 불일치의
    #: 구조적 봉합이자 Codex 반례(시장 이동과 현재 호가 impact 의 분리) 봉합.
    adverse_entry: float
    #: 실제로 무장되는 보호 스톱(quote) = 구조 무효화∧노이즈 완충 경계(ADD 는 살아 있는 스톱).
    armed_stop: float
    #: TP1 의 가까운 쪽 끝(quote). 목표 없는 신호청산 도면은 ``None``.
    target_near_edge: Optional[float]
    #: |reference − 무효화|(quote) — 04/05 가 feasibility 를 정규화한 논지 R.
    r_thesis_quote: float
    #: **이 계약의 유일한 R 분모**(quote) = |사이징 좌표 − 무장 스톱| = 수량이 실제로 나누는 거리
    #: (= ``RiskGeometry.stop_distance_quote``). 비용·엣지 LCB·수량·승인 위험액이 전부 이 자다.
    risk_per_unit_quote: float
    #: 집행 tail 의 금액 환산(quote) — 생산 분모로만 환산한다((b) 봉합). **진입 다리만** 덮는다.
    execution_cost_quote: float
    #: 왕복 비용(수수료 + 2λ)의 금액 환산(quote) — 다리마다 자기 명목가 기준. 1 회만 반영.
    round_trip_cost_quote: float
    #: 목표까지의 총보상(quote, 비용 차감 전). 목표 없으면 ``None``.
    gross_reward_quote: Optional[float]
    #: 왕복 비용을 뺀 순보상(quote). 0 이하 = 이 좌표로는 산술적으로 못 이긴다.
    net_reward_quote: Optional[float]
    gross_rr: Optional[float]
    net_rr: Optional[float]
    #: (집행 tail + 왕복 비용) / ``risk_per_unit_quote`` — **기록값**(게이트 아님, 모듈 docstring 4).
    cost_r: float
    #: min-combine 이 확정한 수량/명목/위험액. 승인 전에는 ``None``.
    quantity: Optional[float]
    notional_quote: Optional[float]
    risk_cash_quote: Optional[float]
    verdict: GeometryVerdict
    reasons: Tuple[str, ...]
    baseline: BaselineComparison
    #: ── census 완결성 (Codex REFUTE R2 항목 7) ──────────────────────────────────────────
    #: 명목/W · 위험/W 같은 **정규화 지표를 이 행 하나로** 재현하려면 평가자산과 자원 좌표가
    #: 같은 행에 있어야 한다. 없으면 census 는 계좌 스냅샷을 시각으로 조인해야 하고, 그 조인은
    #: 승인 시점 W 가 아니라 "가장 가까운 스냅샷" 을 쓰게 되어 분모가 흔들린다.
    #: 승인 시점 평가자산 W. **거부 행에도 실린다**(교정 3차 D — W 는 판정 입력이므로
    #: ``kill_entries`` 같은 사전 거부에서도 알려져 있다. 없으면 census 가 명목/W 를 계좌
    #: 스냅샷 조인으로 복원해야 하고, 그 조인은 "가장 가까운" W 를 쓴다).
    equity_quote: Optional[float] = None
    leverage: Optional[float] = None
    initial_margin_quote: Optional[float] = None
    #: **이 레그 단독** 좌표(진입가·수량·증거금)로 투영한 청산가. ADD 는 부모와 한 포지션이므로
    #: 이 값이 실제 청산가가 아니다 — 합산 값은 아래 ``blended_*`` 가 따로 싣는다(교정 3차 E).
    liquidation_price: Optional[float] = None
    #: 무장 스톱에서 **이 레그 단독** 청산가까지 남은 거리(quote, 손실 방향 양수). 스톱이 청산보다
    #: **먼저** 터지는가 = 이 값 > 0. 승인 시점의 청산 버퍼를 사후에 다시 계산하지 않고 읽게 한다.
    liquidation_headroom_quote: Optional[float] = None
    #: 부모 + 이 레그의 **합산(블렌드)** 좌표로 투영한 청산가와 그 여유. ENTRY 는 얹을 부모가
    #: 없으므로 ``None`` 이고, ADD 는 두 값이 다르다(실측: 부모 2@100 + ADD 6@90 · stop 80 · L4 →
    #: 단독 여유 12.228916 · 합산 여유 10.346386 — 합산이 더 빡빡하다).
    blended_liquidation_price: Optional[float] = None
    blended_liquidation_headroom_quote: Optional[float] = None
    policy_version: str = ECONOMIC_GEOMETRY_POLICY_VERSION

    def __post_init__(self) -> None:
        for name in (
            "entry_reference",
            "band_low",
            "band_high",
            "invalidation_price",
            "sizing_entry",
            "adverse_entry",
            "armed_stop",
        ):
            _positive(getattr(self, name), name)
        for name in (
            "r_thesis_quote",
            "risk_per_unit_quote",
            "execution_cost_quote",
            "round_trip_cost_quote",
        ):
            _non_negative(getattr(self, name), name)
        if not self.reasons and self.verdict is not GeometryVerdict.FEASIBLE:
            raise ValueError("a non-feasible geometry must carry a reason")
        if self.reasons and self.verdict is GeometryVerdict.FEASIBLE:
            raise ValueError("a feasible geometry carries no reason")

    @property
    def stop_fraction(self) -> float:
        """무장 스톱 폭 / 사이징 좌표 — 수량 유도가 쓰는 그 비율(무차원)."""
        return self.risk_per_unit_quote / self.sizing_entry

    def with_equity(self, equity_quote: float) -> "EconomicGeometry":
        """승인 시점 평가자산 W 를 결속한 새 인스턴스 — **판정 전에** 부른다(교정 3차 D).

        W 는 사이징 결과가 아니라 **판정 입력**이다. 사이징 시점에만 실으면 ``kill_entries`` ·
        ``symbol_not_allowed`` 같은 사전 거부 행이 ``equity_quote=None`` 으로 남아, 그 행의
        명목/W · 위험/W 를 census 가 계좌 스냅샷 조인으로 복원해야 한다(그 조인은 승인 시점 W 가
        아니라 "가장 가까운" W 를 쓴다). 두 레인 모두 기하를 푼 직후 이것을 부르므로 허용·거부가
        같은 분모를 갖는다.
        """
        _positive(equity_quote, "equity_quote")
        return EconomicGeometry(**{**self.__dict__, "equity_quote": equity_quote})

    def _headroom(self, liquidation_price: Optional[float]) -> Optional[float]:
        """무장 스톱에서 청산가까지 남은 거리(손실 방향 양수) — 부호 규약 1 곳."""
        if liquidation_price is None:
            return None
        return (
            self.armed_stop - liquidation_price
            if self.side is Side.LONG
            else liquidation_price - self.armed_stop
        )

    def with_sizing(
        self,
        *,
        quantity: float,
        notional_quote: float,
        risk_cash_quote: float,
        leverage: Optional[float] = None,
        initial_margin_quote: Optional[float] = None,
        liquidation_price: Optional[float] = None,
        blended_liquidation_price: Optional[float] = None,
    ) -> "EconomicGeometry":
        """min-combine 이 확정한 수량·자원 좌표를 같은 계약에 결속한 새 인스턴스.

        자원 좌표(레버리지 · 증거금 · 청산가)는 **census 전용**이다 — 어떤 분기도 읽지 않는다.
        평가자산 W 는 여기서 싣지 않는다: 판정 입력이라 거부 행에도 있어야 하므로 ``with_equity``
        가 기하를 푼 직후 결속한다(교정 3차 D). 청산 여유는 여기서 유도한다(무장 스톱 대비 손실
        방향 거리): 원장 소비자가 같은 부호 규약을 다시 발명하지 않게 하려는 것이다.

        ``liquidation_price`` 는 **이 레그 단독** 투영이고 ``blended_liquidation_price`` 는 부모와
        합산한 포지션의 투영이다(ADD 전용 — ENTRY 는 얹을 부모가 없어 ``None``). 두 값은 다르고
        합산 쪽이 더 빡빡하므로, 구분 없이 하나만 실으면 원장이 레그 값을 포지션 값으로 읽는다
        (교정 3차 E).
        """
        _positive(quantity, "quantity")
        _positive(notional_quote, "notional_quote")
        _positive(risk_cash_quote, "risk_cash_quote")
        for name, value in (
            ("leverage", leverage),
            ("initial_margin_quote", initial_margin_quote),
        ):
            if value is not None:
                _positive(value, name)
        for name, value in (
            ("liquidation_price", liquidation_price),
            ("blended_liquidation_price", blended_liquidation_price),
        ):
            # 투영 청산가의 부호는 **방향에 따라 다르다**(교정 3차 F): LONG 은 레버리지가 낮을수록
            # 가격 축 아래로 내려가 0 이하가 될 수 있지만(그 좌표에서는 스톱 전에 청산이 없다),
            # SHORT 은 위로 발산해 항상 양수다 — 같은 1 배 좌표(진입 100 · 수량 1 · 증거금 100 ·
            # mmr 0.004)에서 LONG 은 0, SHORT 은 199.203187251 이다. "1 배면 청산이 없다"는
            # LONG 에서만 참이므로 양수를 강제하지 않고 **유한성만** 요구한다 — 기록을 위해 진입을
            # 죽이지 않는다는 것이 이 필드 계열의 규약이다.
            if value is not None and (
                isinstance(value, bool) or not math.isfinite(value)
            ):
                raise ValueError(f"{name} must be finite")
        return EconomicGeometry(
            **{
                **self.__dict__,
                "quantity": quantity,
                "notional_quote": notional_quote,
                "risk_cash_quote": risk_cash_quote,
                "leverage": leverage,
                "initial_margin_quote": initial_margin_quote,
                "liquidation_price": liquidation_price,
                "liquidation_headroom_quote": self._headroom(liquidation_price),
                "blended_liquidation_price": blended_liquidation_price,
                "blended_liquidation_headroom_quote": self._headroom(
                    blended_liquidation_price
                ),
            }
        )

    def as_payload(self) -> Mapping[str, object]:
        """09 원장(``learn/risk_decisions.RiskDecisionRecord.geometry_json``)이 싣는 요약.

        캡 해제의 census 는 이 payload 로 만든다: 스톱 폭 · 요청/승인 수량 · 명목 · 위험액 ·
        비용 · 옛 정책의 판정까지 한 행에 있어야 "무엇이 얼마나 바뀌었나"를 셀 수 있다.
        """
        return {
            "side": self.side.value,
            "entry_reference": self.entry_reference,
            "band_low": self.band_low,
            "band_high": self.band_high,
            "invalidation_price": self.invalidation_price,
            "sizing_entry": self.sizing_entry,
            "adverse_entry": self.adverse_entry,
            "armed_stop": self.armed_stop,
            "target_near_edge": self.target_near_edge,
            "r_thesis_quote": self.r_thesis_quote,
            "risk_per_unit_quote": self.risk_per_unit_quote,
            "stop_fraction": self.stop_fraction,
            "execution_cost_quote": self.execution_cost_quote,
            "round_trip_cost_quote": self.round_trip_cost_quote,
            "gross_reward_quote": self.gross_reward_quote,
            "net_reward_quote": self.net_reward_quote,
            "gross_rr": self.gross_rr,
            "net_rr": self.net_rr,
            "cost_r": None if math.isinf(self.cost_r) else self.cost_r,
            "quantity": self.quantity,
            "notional_quote": self.notional_quote,
            "risk_cash_quote": self.risk_cash_quote,
            "equity_quote": self.equity_quote,
            "leverage": self.leverage,
            "initial_margin_quote": self.initial_margin_quote,
            "liquidation_price": self.liquidation_price,
            "liquidation_headroom_quote": self.liquidation_headroom_quote,
            "blended_liquidation_price": self.blended_liquidation_price,
            "blended_liquidation_headroom_quote": self.blended_liquidation_headroom_quote,
            "verdict": self.verdict.value,
            "reasons": list(self.reasons),
            "policy_version": self.policy_version,
            "baseline": self.baseline.as_payload(),
        }

    def digest(self) -> str:
        """승인 payload 가 싣는 기하 지문 — 체결 시 게이트가 재유도 대신 이 레코드를 읽는다."""
        payload = {
            "side": self.side.value,
            "entry_reference": self.entry_reference,
            "sizing_entry": self.sizing_entry,
            "adverse_entry": self.adverse_entry,
            "armed_stop": self.armed_stop,
            "invalidation_price": self.invalidation_price,
            "target_near_edge": self.target_near_edge,
            "r_thesis_quote": self.r_thesis_quote,
            "risk_per_unit_quote": self.risk_per_unit_quote,
            "execution_cost_quote": self.execution_cost_quote,
            "round_trip_cost_quote": self.round_trip_cost_quote,
            "quantity": self.quantity,
            "notional_quote": self.notional_quote,
            "risk_cash_quote": self.risk_cash_quote,
            "equity_quote": self.equity_quote,
            "leverage": self.leverage,
            "initial_margin_quote": self.initial_margin_quote,
            "liquidation_price": self.liquidation_price,
            "blended_liquidation_price": self.blended_liquidation_price,
            "verdict": self.verdict.value,
            "policy_version": self.policy_version,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode()).hexdigest()


def planning_stop_distance(
    *, entry_reference: float, invalidation_price: float
) -> float:
    """스톱 후보 거리(quote) = |진입 기준가 − 구조 무효화∧노이즈 완충 경계|.

    04/05 가 ``build_execution_feasibility(risk_per_unit=…)`` 에 넘길 **R 분모**이자 06 이 무장할
    스톱까지의 거리다. 비용은 이 거리를 **넓히지 않는다**(모듈 docstring §스톱): 비용이 감당 안 되면
    그것은 더 먼 스톱이 아니라 하지 말아야 할 거래다.

    구 코드는 이 계산을 네 곳(진입 tick · 04 기회 게이트의 후보 조립과 점유 판정 · fill 재검)이
    각자 인라인으로 복제했고, 06 은 또 다른 자(정책 역산 스톱)로 비용을 환산했다 — 그 이원화가
    불일치 (b) 였다. 이 한 함수가 그 자를 소유한다.
    """
    _positive(entry_reference, "entry_reference")
    _positive(invalidation_price, "invalidation_price")
    distance = abs(entry_reference - invalidation_price)
    if distance <= 0:
        raise ValueError("stop candidate distance must be positive")
    return distance


def sizing_coordinate(
    *,
    side: Side,
    entry_reference: float,
    band_low: float,
    band_high: float,
    sizing_reference: Optional[float] = None,
) -> float:
    """06 이 **수량을 잡는** 좌표(quote) = 밴드 손실측 끝 ∨ 승인 시점 adverse 호가.

    두 좌표 중 손실측으로 **더 먼 쪽**만 채택한다(단조 fail-closed): 밴드 안 어디서 체결돼도
    위험 ≤ 예산이라는 E-1 불변식과, 승인->체결 사이 시장 변위를 예산에 반영하는 E-4 를 함께
    만족한다. ``solve_economic_geometry`` 와 진입 허용영역 계산이 이 한 함수를 공유한다.
    """
    long_side = side is Side.LONG
    band_edge = band_high if long_side else band_low
    coordinate = (
        max(entry_reference, band_edge) if long_side else min(entry_reference, band_edge)
    )
    if sizing_reference is not None:
        if not math.isfinite(sizing_reference) or sizing_reference <= 0:
            raise ValueError("sizing_reference must be finite and positive")
        coordinate = (
            max(coordinate, sizing_reference)
            if long_side
            else min(coordinate, sizing_reference)
        )
    return coordinate


def sizing_risk_per_unit(
    *,
    side: Side,
    entry_reference: float,
    band_low: float,
    band_high: float,
    armed_stop: float,
    sizing_reference: Optional[float] = None,
) -> float:
    """이 계약의 **단일 R 분모**(quote) = |사이징 좌표 − 무장 스톱|.

    ``entry.execution_policy.entry_region_verdict`` 를 부르는 세 지점(05 pre-claim 게이트 · 06 의
    maker resting 검사 · 07 체결 fence)이 같은 자로 영역을 재게 하는 함수다. 구 코드는 pre-claim 만
    ``|reference − 무효화|`` 로 재고 나머지 둘은 승인 좌표 기준이라, 한 지점이 통과시킨 진입을 다른
    지점이 다른 폭으로 판정했다(quant REFUTE S3-3).
    """
    return abs(
        sizing_coordinate(
            side=side,
            entry_reference=entry_reference,
            band_low=band_low,
            band_high=band_high,
            sizing_reference=sizing_reference,
        )
        - armed_stop
    )


def solve_economic_geometry(
    *,
    side: Side,
    entry_reference: float,
    band_low: float,
    band_high: float,
    invalidation_price: float,
    target_near_edge: Optional[float],
    execution_cost_tail_r: float,
    cost_r_denominator_quote: float,
    cost_rates: RoundTripCostRates,
    touch_to_fill_cost_tail_r: Optional[float] = None,
    sizing_reference: Optional[float] = None,
    armed_stop_override: Optional[float] = None,
    baseline: BaselinePolicy = DEFAULT_BASELINE_POLICY,
    baseline_inputs: BaselineInputs = _NO_BASELINE_INPUTS,
) -> EconomicGeometry:
    """한 거래의 좌표·비용·판정을 한 번에 푼다 (pure — I/O·시계 없음, **total**).

    풀이 순서(순환 없음):

    1. ``execution_cost_quote = tail_r x 생산 분모`` — (b) 봉합. 소비자의 R 과 무관한 금액.
    2. ``sizing_entry`` = 밴드 손실측 끝 ∨ ``sizing_reference``(승인 시점 adverse 호가) 중
       **손실측으로 더 먼 쪽**. 단조 fail-closed.
    3. ``adverse_entry`` = (``sizing_entry`` + 현재 호가에서의 추가 체결비용) ∨ (reference ±
       집행 tail) — (a) 봉합 + Codex 반례 봉합. 앞항은 "이 호가에서 실제로 체결되려면 얼마나 더
       내는가"(touch→VWAP), 뒷항은 "밴드 선언 이후 시장이 얼마나 움직였나"다. 두 성분을 분리해
       ``max`` 로 취하므로 스프레드가 두 번 계상되지 않는다.
    4. ``round_trip_cost_quote`` = ``auto_trade.execution_costs`` 의 정확식 — 다리마다 자기
       요율·자기 명목가(모듈 docstring §비용 모델). 목표가 없으면 청산 명목가를 모르므로 진입
       명목가로 근사한다(기록값 전용).
    5. ``armed_stop`` = 구조 무효화∧노이즈 완충 경계 그 자체. ``armed_stop_override`` 가 주어지면
       (ADD 레인의 살아 있는 보호 스톱) 그것을 그대로 쓴다 — no-retreat 권한은 08 이 소유하므로
       이 계약이 스톱을 다시 유도하지 않는다.
    6. R 분모(= ``|sizing_entry - armed_stop|``) · 보상 · 판정(``net_reward <= 0`` 배제만).

    **total**: 퇴화 입력(무효화가 기준가와 같음 · 뒤집힌 밴드 · 좌표가 가격 축을 벗어남)은 예외가
    아니라 ``INVALID`` 기하로 돌려준다(safety REFUTE S2 — ADD 레인에서 사유를 쌓아둔 채 이 함수가
    raise 하면 그 사유가 소비되지 못하고 manage tick 이 폭발한다). 프로그래밍 오류(음수 가격·
    비유한 입력)는 계속 raise 한다 — 그것은 시장 조건이 아니다.

    ``touch_to_fill_cost_tail_r`` 는 "이미 adverse 터치 가격을 쥔 소비자가 그 위에 **더** 낼
    비용"(무차원, 생산 분모 단위)이다. ``None`` 이면 전체 tail 을 쓴다(더 보수적).
    """
    for name, value in (
        ("entry_reference", entry_reference),
        ("band_low", band_low),
        ("band_high", band_high),
        ("invalidation_price", invalidation_price),
        ("cost_r_denominator_quote", cost_r_denominator_quote),
    ):
        _positive(value, name)
    _non_negative(execution_cost_tail_r, "execution_cost_tail_r")
    if not isinstance(cost_rates, RoundTripCostRates):
        raise TypeError("cost_rates must be a RoundTripCostRates")
    if touch_to_fill_cost_tail_r is not None:
        _non_negative(touch_to_fill_cost_tail_r, "touch_to_fill_cost_tail_r")

    long_side = side is Side.LONG
    r_thesis_quote = abs(entry_reference - invalidation_price)

    # 1. 집행 tail 을 **생산 분모로만** 금액 환산한다((b)).
    execution_cost_quote = execution_cost_tail_r * cost_r_denominator_quote
    touch_to_fill_cost_quote = (
        execution_cost_quote
        if touch_to_fill_cost_tail_r is None
        else touch_to_fill_cost_tail_r * cost_r_denominator_quote
    )

    # 2. 사이징 좌표 — 밴드 손실측 끝 ∨ 승인 시점 adverse 호가(단조 fail-closed, 공용 함수).
    sizing_entry = sizing_coordinate(
        side=side,
        entry_reference=entry_reference,
        band_low=band_low,
        band_high=band_high,
        sizing_reference=sizing_reference,
    )

    if band_low > band_high or r_thesis_quote <= 0:
        # 뒤집힌 밴드 / 무효화가 기준가 위 — 어느 쪽도 이 좌표로 잴 거래가 아니다.
        return _degenerate(
            side=side,
            entry_reference=entry_reference,
            band_low=band_low,
            band_high=band_high,
            invalidation_price=invalidation_price,
            sizing_entry=sizing_entry,
            r_thesis_quote=r_thesis_quote,
            execution_cost_quote=execution_cost_quote,
            lane=baseline_inputs.lane,
        )

    # 3. 판정 앵커 — 승인 좌표보다 관대할 수 없다((a)) + 현재 호가의 추가 체결비용((4) 반례).
    quote_anchor = (
        sizing_entry + touch_to_fill_cost_quote
        if long_side
        else sizing_entry - touch_to_fill_cost_quote
    )
    tail_anchor = (
        entry_reference + execution_cost_quote
        if long_side
        else entry_reference - execution_cost_quote
    )
    adverse_entry = (
        max(quote_anchor, tail_anchor) if long_side else min(quote_anchor, tail_anchor)
    )

    # 5. 스톱 = 구조 무효화∧노이즈 완충 경계. 비용은 이것을 넓히지 않는다 — 논지가 죽은 가격
    # 너머까지 보호선을 미는 것은 보호가 아니라 "비싸니 더 오래 틀린 채로 있겠다"이다.
    # 사이징 좌표(승인 시점 호가)도 이것을 움직이지 않는다(스톱은 논지 기하 소유).
    if armed_stop_override is not None:
        _positive(armed_stop_override, "armed_stop_override")
        armed_stop = armed_stop_override
    else:
        armed_stop = invalidation_price

    if adverse_entry <= 0 or armed_stop <= 0:
        # 퇴화 좌표(비용이 가격 전체를 먹거나 무효화가 진입 반대편 끝을 넘음). 판정 불가 =
        # 거부이지 예외가 아니다 — 이 함수는 total 이어야 06 의 사유 목록에 합류할 수 있다.
        return _degenerate(
            side=side,
            entry_reference=entry_reference,
            band_low=band_low,
            band_high=band_high,
            invalidation_price=invalidation_price,
            sizing_entry=sizing_entry,
            r_thesis_quote=r_thesis_quote,
            execution_cost_quote=execution_cost_quote,
            lane=baseline_inputs.lane,
        )

    reasons: list[str] = []
    # 스톱은 **두 좌표 모두**의 손실 쪽에 있어야 한다(quant REFUTE S3-4). 사이징 좌표만 보면
    # LONG 기준가 위에 있는 무효화가 밴드 안에 있을 때(예: ref 100 · 무효화 100.5 · 밴드 상단
    # 101) 통과해버린다 — 그 자리는 "진입하자마자 이미 논지가 죽은" 좌표이지 보호선이 아니다.
    # LONG 은 ``sizing_entry >= entry_reference`` 이므로 기준가 쪽이 항상 더 엄격한 조건이다.
    nearest_entry = min(sizing_entry, entry_reference) if long_side else max(
        sizing_entry, entry_reference
    )
    if (long_side and armed_stop >= nearest_entry) or (
        not long_side and armed_stop <= nearest_entry
    ):
        reasons.append("armed_stop_not_on_loss_side")
    # 6. **단일 R 분모** — 수량이 실제로 나누는 거리(모듈 docstring §R 분모는 하나다).
    risk_per_unit_quote = abs(sizing_entry - armed_stop)

    # 보상·비용. 수수료/지연은 다리마다 **자기 요율·자기 명목가**에 붙는다(층 밖 정확식).
    gross_reward: Optional[float] = None
    net_reward: Optional[float] = None
    gross_rr: Optional[float] = None
    net_rr: Optional[float] = None
    if target_near_edge is not None:
        if not math.isfinite(target_near_edge) or target_near_edge <= 0:
            raise ValueError("target_near_edge must be finite and positive")
        gross_reward = (
            target_near_edge - adverse_entry
            if long_side
            else adverse_entry - target_near_edge
        )
        round_trip_cost = round_trip_cost_quote(
            side=side,
            entry_price=adverse_entry,
            exit_price=target_near_edge,
            rates=cost_rates,
        )
        net_reward = net_reward_quote(
            side=side,
            entry_price=adverse_entry,
            target_price=target_near_edge,
            rates=cost_rates,
        )
    else:
        # 목표가 없으면 청산 명목가를 모른다 — 진입 명목가로 근사한다. 이 근사는 ``cost_r``
        # 기록에만 들어가고 배제 조건에는 참여하지 않는다.
        round_trip_cost = round_trip_cost_quote(
            side=side, entry_price=adverse_entry, exit_price=None, rates=cost_rates
        )

    if not math.isfinite(risk_per_unit_quote) or risk_per_unit_quote <= 0:
        # 사이징 좌표가 이미 스톱에 닿았거나 관통했다 — 나눌 리스크 다리가 없다.
        reasons.append("adverse_entry_through_armed_stop")
        cost_r = float("inf")
    else:
        cost_r = (execution_cost_quote + round_trip_cost) / risk_per_unit_quote
        if gross_reward is not None:
            gross_rr = gross_reward / risk_per_unit_quote
            net_rr = (net_reward or 0.0) / risk_per_unit_quote
    if net_reward is not None and net_reward <= 0:
        # 목표가 왕복 비용을 못 갚는다 = 정확히 맞아도 손실. 목표가 너무 가깝든(비용 불감당)
        # 앵커가 목표 쪽으로 너무 밀렸든 같은 산술이다. **유일한 배제 조건**이며 적용 범위는
        # 모듈 docstring 3 에 명시돼 있다(단일 목표·전량 청산·비용 정확).
        reasons.append("target_cannot_pay_round_trip")

    verdict = GeometryVerdict.INVALID if reasons else GeometryVerdict.FEASIBLE

    baseline_comparison = _baseline_comparison(
        baseline=baseline,
        inputs=baseline_inputs,
        side=side,
        entry_reference=entry_reference,
        band_low=band_low,
        band_high=band_high,
        armed_stop=armed_stop,
        campaign_entry=adverse_entry,
        target_near_edge=target_near_edge,
        r_thesis_quote=r_thesis_quote,
        execution_cost_tail_r=execution_cost_tail_r,
    )
    return EconomicGeometry(
        side=side,
        entry_reference=entry_reference,
        band_low=band_low,
        band_high=band_high,
        invalidation_price=invalidation_price,
        sizing_entry=sizing_entry,
        adverse_entry=adverse_entry,
        armed_stop=armed_stop,
        target_near_edge=target_near_edge,
        r_thesis_quote=r_thesis_quote,
        risk_per_unit_quote=max(risk_per_unit_quote, 0.0),
        execution_cost_quote=execution_cost_quote,
        round_trip_cost_quote=round_trip_cost,
        gross_reward_quote=gross_reward,
        net_reward_quote=net_reward,
        gross_rr=gross_rr,
        net_rr=net_rr,
        cost_r=cost_r,
        quantity=None,
        notional_quote=None,
        risk_cash_quote=None,
        verdict=verdict,
        reasons=tuple(reasons),
        baseline=baseline_comparison,
    )


def _degenerate(
    *,
    side: Side,
    entry_reference: float,
    band_low: float,
    band_high: float,
    invalidation_price: float,
    sizing_entry: float,
    r_thesis_quote: float,
    execution_cost_quote: float,
    lane: BaselineLane,
) -> EconomicGeometry:
    """퇴화 좌표의 ``INVALID`` 기하 — 예외 대신 사유로 돌려준다.

    baseline 은 **재현 불가**로 남긴다(``gates=()``): 옛 구현도 이 좌표에서는 스톱/앵커를 만들지
    못했으므로 "옛 정책은 통과시켰다"고 셀 근거가 없다.
    """
    return EconomicGeometry(
        side=side,
        entry_reference=entry_reference,
        band_low=band_low,
        band_high=band_high,
        invalidation_price=invalidation_price,
        sizing_entry=sizing_entry,
        adverse_entry=sizing_entry,
        armed_stop=sizing_entry,
        target_near_edge=None,
        r_thesis_quote=r_thesis_quote,
        risk_per_unit_quote=0.0,
        execution_cost_quote=execution_cost_quote,
        round_trip_cost_quote=0.0,
        gross_reward_quote=None,
        net_reward_quote=None,
        gross_rr=None,
        net_rr=None,
        cost_r=float("inf"),
        quantity=None,
        notional_quote=None,
        risk_cash_quote=None,
        verdict=GeometryVerdict.INVALID,
        reasons=("economic_geometry_degenerate",),
        baseline=BaselineComparison(
            lane=lane,
            anchor=None,
            stop_price=None,
            policy_stop_fraction=0.0,
            reward_to_risk=None,
            entry_cost_r=None,
            gates=(),
            would_deny=(),
        ),
    )


def _fill_risk_drift(*, fill_price: float, stop_price: float, budget: float) -> float:
    """옛 ``risk.units.fill_risk_drift`` 와 같은 정의(재현 전용, 층 의존 없이 국소 계산)."""
    if budget <= 0:
        return float("inf")
    return abs(fill_price - stop_price) / budget


def _baseline_comparison(
    *,
    baseline: BaselinePolicy,
    inputs: BaselineInputs,
    side: Side,
    entry_reference: float,
    band_low: float,
    band_high: float,
    armed_stop: float,
    campaign_entry: float,
    target_near_edge: Optional[float],
    r_thesis_quote: float,
    execution_cost_tail_r: float,
) -> BaselineComparison:
    """**옛 구현**이 이 입력에서 냈을 좌표·비율·거부 사유 (관측 전용).

    재현 대상은 커밋 ``79e68e88`` 의 두 레인이다:

    * ENTRY(``risk/engine.evaluate_entry_intent``) — ``policy_stop_fraction = risk_fraction /
      target_notional_fraction`` → ``stop_fraction = max(policy, invalidation_fraction)`` →
      ``protective_stop = ref x (1 -/+ stop_fraction)``; tail 은 **그 옛 R** 로 되곱아
      (``tail_r x |ref - protective_stop|``) ``adverse = max(밴드 손실측 끝, ref ± tail)``;
      게이트 4종(``target_reward_under_fee_floor`` · ``reward_to_risk_below_floor`` ·
      ``passive_limit_risk_drift_exceeded`` · ``entry_cost_over_fee_floor``).
      승인 시점 호가(``sizing_reference``)는 옛 **앵커/RR** 판정에 들어가지 않았으므로 여기서도
      앵커에는 넣지 않는다. 다만 옛 **사이징 좌표**는 그 호가를 반영했고 drift 게이트의 예산은
      그 좌표에서 나왔으므로, ``BaselineInputs.approval_quote`` 로 받아 그 게이트에만 반영한다.
    * ADD(``risk/management.evaluate_management_intent``) — 스톱은 살아 있는
      ``position.current_stop``(= ``armed_stop``), tail 은 자기일관(``tail_r x |worst_fill −
      stop|``), 게이트 3종(``target_reward_under_fee_floor`` · ``reward_to_risk_below_floor`` ·
      ``add_rung_reward_under_fee_floor``). ENTRY 전용 비용/스톱 게이트는 **적용하지 않는다**.

    레인이 ``NONE`` 이면 재현 대상이 아니므로 아무 게이트도 평가하지 않는다.
    """
    long_side = side is Side.LONG
    fee = baseline.round_trip_fee_fraction
    min_target_reward = (
        fee / baseline.max_entry_cost_r if baseline.max_entry_cost_r > 0 else float("inf")
    )
    if inputs.lane is BaselineLane.NONE:
        return BaselineComparison(
            lane=inputs.lane,
            anchor=None,
            stop_price=None,
            policy_stop_fraction=0.0,
            reward_to_risk=None,
            entry_cost_r=None,
            gates=(),
            would_deny=(),
        )

    gates: list[str] = []
    would_deny: list[str] = []
    policy_stop_fraction = 0.0
    entry_cost_r: Optional[float] = None
    if inputs.lane is BaselineLane.ENTRY:
        if inputs.risk_fraction is not None and baseline.target_notional_fraction > 0:
            policy_stop_fraction = inputs.risk_fraction / baseline.target_notional_fraction
        stop_fraction = max(policy_stop_fraction, r_thesis_quote / entry_reference)
        baseline_stop = (
            entry_reference * (1.0 - stop_fraction)
            if long_side
            else entry_reference * (1.0 + stop_fraction)
        )
        old_r = abs(entry_reference - baseline_stop)
        old_tail = execution_cost_tail_r * old_r
        band_edge = band_high if long_side else band_low
        anchor = (
            max(band_edge, entry_reference + old_tail)
            if long_side
            else min(band_edge, entry_reference - old_tail)
        )
    else:
        # ADD: 옛 레인은 worst fill(= 손실측 밴드 끝)에서 살아 있는 스톱까지를 R 로 삼았고, 스톱을
        # 역산하지 않았다 — 그래서 ``policy_stop_fraction`` 은 0(해당 없음)으로 남는다.
        baseline_stop = armed_stop
        worst_fill = band_high if long_side else band_low
        old_tail = execution_cost_tail_r * abs(worst_fill - baseline_stop)
        anchor = worst_fill + old_tail if long_side else worst_fill - old_tail
        stop_fraction = 0.0

    if target_near_edge is not None:
        gates.append("target_reward_under_fee_floor")
        reward_fraction = (
            (target_near_edge - anchor) / anchor
            if long_side
            else (anchor - target_near_edge) / anchor
        )
        if reward_fraction < min_target_reward:
            would_deny.append("target_reward_under_fee_floor")
    baseline_rr: Optional[float] = None
    leg1_rr: Optional[float] = None
    campaign_rr: Optional[float] = None
    if target_near_edge is not None:
        gates.append("reward_to_risk_below_floor")
        reward_distance = (
            target_near_edge - anchor if long_side else anchor - target_near_edge
        )
        risk_distance = anchor - baseline_stop if long_side else baseline_stop - anchor
        if not math.isfinite(risk_distance) or risk_distance <= 0.0:
            would_deny.append("reward_to_risk_below_floor")
        else:
            baseline_rr = reward_distance / risk_distance
            if inputs.planned_add_reference is not None:
                leg1_rr = baseline_rr
                add_frac = inputs.planned_add_frac
                blended = (1.0 - add_frac) * anchor + add_frac * inputs.planned_add_reference
                campaign_risk = blended - baseline_stop if long_side else baseline_stop - blended
                campaign_reward = target_near_edge - blended if long_side else blended - target_near_edge
                retired_policy_campaign_rr = None
                # Wrong-side or degenerate geometry must not turn profitable through abs().
                if (math.isfinite(campaign_risk) and campaign_risk > 0
                        and math.isfinite(campaign_reward) and campaign_reward >= 0):
                    retired_policy_campaign_rr = campaign_reward / campaign_risk
                    if not math.isfinite(retired_policy_campaign_rr):
                        retired_policy_campaign_rr = None
                baseline_rr = retired_policy_campaign_rr
            if baseline_rr is None or baseline_rr < baseline.min_reward_to_risk:
                would_deny.append("reward_to_risk_below_floor")

    if inputs.planned_add_reference is not None and target_near_edge is not None:
        # Actual planned fill/stop coordinates, independent of the retired policy's anchor/stop.
        add_frac = inputs.planned_add_frac
        blended = (1.0 - add_frac) * campaign_entry + add_frac * inputs.planned_add_reference
        campaign_risk = blended - armed_stop if long_side else armed_stop - blended
        campaign_reward = target_near_edge - blended if long_side else blended - target_near_edge
        if (math.isfinite(campaign_risk) and campaign_risk > 0
                and math.isfinite(campaign_reward) and campaign_reward >= 0):
            campaign_rr = campaign_reward / campaign_risk
            if not math.isfinite(campaign_rr):
                campaign_rr = None

    if inputs.lane is BaselineLane.ENTRY:
        if inputs.passive_limit_price is not None:
            gates.append("passive_limit_risk_drift_exceeded")
            # 옛 레인의 **사이징 좌표**는 승인 시점 호가(E-4)를 반영했고, 그 좌표에서 옛 스톱까지가
            # 이 게이트의 예산 분모였다. 밴드 끝으로만 나누면 옛 구현이 통과시킨 drift 를 거부로
            # 기록해 census 가 거짓이 된다(Codex REFUTE R2 항목 6: 호가 103.1 · 스톱 97 →
            # 옛 분모 6.1 · drift 0.9836 통과인데 밴드 분모 4.0 이면 1.5 거부). 옛 **앵커**는
            # 이 호가를 무시했으므로(위 anchor 계산) 반영은 이 게이트에만 한정한다.
            old_sizing_entry = sizing_coordinate(
                side=side,
                entry_reference=entry_reference,
                band_low=band_low,
                band_high=band_high,
                sizing_reference=inputs.approval_quote,
            )
            drift = _fill_risk_drift(
                fill_price=inputs.passive_limit_price,
                stop_price=baseline_stop,
                budget=abs(old_sizing_entry - baseline_stop),
            )
            if drift > baseline.max_fill_risk_drift:
                would_deny.append("passive_limit_risk_drift_exceeded")
        if fee > 0 and baseline.max_entry_cost_r > 0:
            gates.append("entry_cost_over_fee_floor")
            entry_cost_r = fee / stop_fraction if stop_fraction > 0 else float("inf")
            if entry_cost_r > baseline.max_entry_cost_r:
                would_deny.append("entry_cost_over_fee_floor")
    elif inputs.ladder_reference is not None:
        gates.append("add_rung_reward_under_fee_floor")
        improvement = (
            (inputs.ladder_reference - anchor) / inputs.ladder_reference
            if long_side
            else (anchor - inputs.ladder_reference) / inputs.ladder_reference
        )
        if improvement < min_target_reward:
            would_deny.append("add_rung_reward_under_fee_floor")

    return BaselineComparison(
        lane=inputs.lane,
        anchor=anchor,
        stop_price=baseline_stop,
        policy_stop_fraction=policy_stop_fraction,
        reward_to_risk=baseline_rr,
        leg1_reward_to_risk=leg1_rr,
        campaign_rr=campaign_rr,
        entry_cost_r=entry_cost_r,
        gates=tuple(gates),
        would_deny=tuple(would_deny),
    )


__all__ = [
    "BaselineComparison",
    "BaselineInputs",
    "BaselineLane",
    "BaselinePolicy",
    "DEFAULT_BASELINE_POLICY",
    "DEFAULT_ENTRY_GEOMETRY_POLICY",
    "DEFAULT_RECLAIM_REGION_SPAN_MULT",
    "ECONOMIC_GEOMETRY_POLICY_VERSION",
    "EconomicGeometry",
    "EntryGeometryPolicy",
    "GeometryVerdict",
    "planning_stop_distance",
    "sizing_coordinate",
    "sizing_risk_per_unit",
    "solve_economic_geometry",
]
