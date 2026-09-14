"""이익 목표(TP1)의 **비용 하한** — 수수료가 이미 먹어버릴 목표는 목표가 아니다.

## 왜 이 파일이 생겼나 (2026-07-26 실측)

무기 9개가 각자 같은 코드를 복제해 "진입 너머 가장 가까운 레벨"을 TP1 으로 삼았다
(``candidates = [level for level in level_book.supports if level.hi < entry.low]`` 계열).
레벨북은 무기가 요청한 전 타임프레임을 담고 3m 프로파일의 그리드 해상도는 **0.019%** 이므로,
"가장 가까운 레벨"은 사실상 마크에 붙어 있는 노이즈 노드가 된다.

라이브 공개데이터 실측(2026-07-26, 6심볼 × 양방향 = 12면, 프로덕션 fetch limit):

    선택된 TP1 거리: 중앙 **0.058%** · 최소 0.001% · 최대 1.846%
    왕복 수수료 0.08% 미만 목표: **7/12** · 마이크로 TF 가 목표: 9/12

(이 실측은 왕복 0.08% 를 가정하고 집계한 것이다. 2026-07-26 실제 요율 확인으로 왕복은 **0.10%**
가 됐으므로 — taker 0.05%, Binance USDⓈ-M Regular User — 위 7/12 는 하한이지 상한이 아니다.
재집계 없이 숫자만 고쳐 쓰지 않는다.)

**즉 목표의 절반 이상이 왕복 수수료보다 가까웠다** — 정확히 맞아도 손실인 목표다. 그런데 이걸 막는
게이트가 파이프라인에 하나도 없었다:
  * ``validate_scenario_geometry`` (scenario/geometry.py) — 목표가 진입 **너머**인지 순서만 본다.
  * ``cost_edge_pending`` eligibility — 전 무기가 선언했지만 해소하는 소비자가 없던 paper
    tiger. **2026-08-04 T3 투어에서 전수 제거**(실제 비용 게이트 = 아래 reward floor + 06
    feasibility·max_entry_cost_r — 허수 '대기' 상태가 disposition 진단을 오염시키던 것 청산).
  * ``RiskLimits.max_entry_cost_r`` 게이트 (risk/engine.py) — ``fee / stop_fraction`` 즉
    **스톱** 거리만 검사했다. 목표는 아무리 가까워도 통과했다. (S03 에서 그 게이트는 폐지되고
    유도된 손익분기 ``cost_r >= 1`` 로 대체됐다 — 임의 배수 없이.)

## 임계 = 왕복 비용 그 자체 (임의 배수 0개 — S03 교정 2차, 2026-09-08)

2026-07-26 판은 하한을 ``round_trip_fee_fraction / max_entry_cost_r`` (= 0.0010 / 0.33 =
**0.3030%**)로 두었다. 그 배수는 강등된 다이얼(§15.2)에서 빌려온 것이었고, S03 1 차 교정은 그것을
**거부** 경로에서만 걷어내고 **선택** 경로에는 남겨 두었다. Codex REFUTE R2 항목 1 이 그 잔재가
여전히 실제 진입을 막는다는 것을 실증했다: 후보가 하나뿐인데 그것이 0.3030% 안쪽이면
``nearest_target_clearing_cost`` 가 ``None`` 을 돌려주고, A 무기는 ``pullback_geometry_incomplete``
로 DEFER 한다 — "선택 기준이니 진입 제약이 아니다" 라는 변론은 성립하지 않는다.

그래서 하한은 **왕복 비용을 정확히 갚는 수익률** 하나다 — 06 의 유일한 배제 조건
(``net_reward > 0``)과 **같은 함수**(``auto_trade.execution_costs.
min_cost_recovery_reward_fraction``)를 부른다. 기본 요율에서 LONG **0.12007%** ·
SHORT **0.11993%** 이고, 방향이 다른 이유는 진입가가 분모이기 때문이다(§방향).

이렇게 두면 04 가 06 보다 빡빡해지는 방향의 실패가 **구성상** 불가능하다: 두 층이 한 부등식을
읽으므로 "06 이 살릴 목표를 04 가 죽인다"가 성립하려면 같은 함수가 두 값을 내야 한다.

**문헌 교차검증 (2026-07-26 조사, 판정만 갱신).** 최적 집행 이론의 비용/알파 비는 선형 임팩트에서
1/2, 제곱근 임팩트에서 2/3 다("The Cost of Misspecifying Price Impact", arXiv:2306.00599 · 계보 =
Gârleanu & Pedersen, JF 68(6) 2013) — 즉 문헌은 **"비용/엣지 상한이 상수"라는 형태**를 지지하지만
그 상수를 이 층이 임의로 고를 근거는 주지 않는다(고정 배수 3 배의 1 차 출처는 조사 범위에서
발견되지 않았다 — 학계 표준은 break-even transaction cost 역산, Novy-Marx & Velikov, RFS 29(1)
2016). 그 상수는 측정에서 나와야 하고(§15.2·§15.4), 그때까지 이 층이 아는 참인 하한은 **손익분기**
하나다. 목표를 더 멀리 밀 이유가 생기면 그것은 여기 상수가 아니라 엣지 LCB 가 소유한다.

##  방향 (LONG ≠ SHORT)

같은 수익률이라도 손익분기 수익률은 방향에 따라 다르다 — 진입가가 분모이기 때문이다. 첫 판은
LONG 식 하나를 SHORT 에도 적용해, 06 이 순보상 **+0.000072** 로 통과시키는 SHORT(진입 100 ·
목표 99.88)를 04 가 ``target_inside_cost_floor`` 로 죽였다(Codex REFUTE R2 항목 3). 그래서 이
모듈의 하한 함수는 전부 ``side`` 를 받는다.

## 거부가 아니라 **다음 목표로 밀기**

하한 미달이면 시나리오를 죽이는 것이 정답이 아니다(진입 고사). 후보 목록에서 하한을 넘는 **가장
가까운** 레벨로 목표를 민다. 위 실측에서 12면 중 10면이 더 먼 유효 후보를 갖고 있었다
(예: BTC LONG 3m@0.001% → 4h@0.591%). 하한을 넘는 후보가 하나도 없을 때만 ``None`` 을 돌려주고,
그때는 각 무기의 기존 ``BlueprintCannotMaterialize`` 경로가 그대로 동작한다 — 새 실패 모드가 아니다.

## 두 번째 하한은 S03(2026-09-08)에서 **철회**됐다

2026-09-05 에는 04 의 목표 하한을 ``max(수수료 하한, min_reward_to_risk x stop_fraction(style))``
로 올렸다. 06 이 ``reward_to_risk_below_floor`` 로 거부할 목표를 04 가 애초에 안 고르게 하려던
사전 필터였다. S03 에서 그 06 게이트가 **기준값으로 강등**됐으므로(DESIGN_V2_REBUILD §15.2 — 1.2 는
측정값이 아니라 prior 였다) 이 사전 필터를 그대로 두면 **04 가 06 보다 빡빡해진다** — 06 이 살릴
목표를 04 가 버리는 방향이라 금지다. 그래서 composition root 는 ``min_reward_to_risk`` 와
``stop_fraction_by_style`` 을 더 이상 주입하지 않고(app/bootstrap.py), 04 에 남는 하한은 **손익분기
하한 하나**다. 두 필드는 직접 조립하는 실험 도구를 위해 남지만 프로덕션에서는 0/빈 값이다.

같은 개정에서 사전 지도가 지목한 latent coupling 도 함께 사라졌다: ``stop_fraction_by_style`` 은
``style_base_r / target_notional_fraction`` 이라 티어 배수(0.6~1.4)를 몰라 06 의 실제 스톱과 최대
±40% 어긋났는데, 06 의 스톱이 이제 **구조 무효화 ∧ 노이즈 완충** 이라 위험 비율·티어와 무관해졌다 —
티어를 반영해 패치할 대상 자체가 없어진 것이다(패치가 아니라 결합 제거).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Iterable, Mapping, Optional

from auto_trade.execution_costs import (
    RoundTripCostRates,
    min_cost_recovery_reward_fraction,
)
from auto_trade.structure.models import Level
from auto_trade.strategies.models import Side

# 층 역전 금지 (2026-07-26 실사고). ``RiskLimits`` 를 여기서 직접 import 하면
# ``scenario -> risk -> entry -> scenario`` 순환이 생긴다. 따라서 이 모듈은 작은 값 계약만 소유하고,
# composition root가 실제 런타임 fee/max-cost를 한 번 해석한 뒤 ``StructuralTargetPolicy`` 로 주입한다.
# 아래 기본값은 직접 조립하는 순수 단위테스트/도구의 호환 기본이며, 프로덕션 bootstrap은 이 기본에
# 의존하지 않는다. 기본값 항등식과 런타임 override 전파는 각각 테스트로 잠근다.
# = app.fees.DEFAULT_TAKER_FEE_RATE (0.0005) x 2 sides. 수수료만 — 진입측 book 비용(스프레드·
# impact)은 04 feasibility 소유라 여기 더하지 않는다(이중 계상 금지).
_ROUND_TRIP_FEE_FRACTION = 0.0010
# 체결 다리당 지연 슬리피지 = app.fees.DEFAULT_LATENCY_ADVERSE_MOVE_BPS(1bp) 의 fraction.
# S03: 하한은 수수료 + 2λ = ``round_trip_cost_fraction`` 이 소유한다(아래
# ``min_cost_recovery_reward_fraction_for``). 합으로 두지 않고 λ 로 두는 이유: 어떤 fee 를 주입해도
# 비용 >= 수수료 가 **구성상** 성립해 두 값이 뒤집힐 수 없다(``RiskLimits`` 와 같은 규약).
_LATENCY_LEG_COST_FRACTION = 0.0001
# 강등된 ``RiskLimits.max_entry_cost_r``. **목표 하한은 더 이상 이 값을 읽지 않는다**(위 §임계).
# 사다리 rung 배수도 S03 교정 3차에서 폐지됐으므로(``ladder.LadderConfig`` — rung 실익 판정은 06
# ADD 레인이 소유한다), 남은 소비자는 08 스톱 노이즈 바닥(``PayoffConfig.min_stop_fee_mult``)뿐
# 이고 그 강등은 이 슬라이스 범위 밖이다(``P/manage/**`` 무접촉 — 세션 결과 §7-b 후속).
_MAX_ENTRY_COST_R = 0.33


@dataclass(frozen=True)
class StructuralTargetPolicy:
    """Scenario-layer economic geometry injected from the composition root.

    The scenario layer deliberately does not import ``RiskLimits`` or ``RuntimeConfig``.  The
    composition root resolves those owners once and passes their actual values down through this
    small immutable contract, so a runtime fee override cannot fork target selection from 06.
    """

    round_trip_fee_fraction: float = _ROUND_TRIP_FEE_FRACTION
    #: 체결 다리당 지연 슬리피지(fraction). 수수료와 합쳐 왕복 **집행 비용**이 되고, S03 의
    #: **거부** 하한은 그 합을 읽는다. composition root 가 06 과 같은 ``limits`` 에서 해석해
    #: 주입하므로 층 간 이원화가 없다(``RiskLimits.latency_leg_cost_fraction`` 과 같은 값).
    latency_leg_cost_fraction: float = _LATENCY_LEG_COST_FRACTION
    #: 강등된 비용/리스크 상한. **목표 하한은 이 값을 읽지 않는다**(S03 교정 2차 — 그 배수가
    #: 목표 선택에서 실제 진입을 DEFER 로 막고 있었다). 사다리 rung 배수도 교정 3차에서 폐지돼
    #: 04 안에는 소비자가 없다 — 08 스톱 노이즈 바닥이 아직 같은 값을 읽으므로 필드는 존속한다.
    max_cost_to_reward: float = _MAX_ENTRY_COST_R
    #: 06 의 보상/리스크 하한이었다. **S03 에서 0(비활성)이 프로덕션 기본이 됐다**: 06 의 RR
    #: 게이트(``RiskLimits.min_reward_to_risk`` 1.2)가 기준값으로 강등됐으므로(§15.2), 04 가
    #: 그 하한으로 목표를 미리 밀면 **04 가 06 보다 빡빡해진다** — 살릴 수 있는 목표를 버리는
    #: 방향이라 금지다. 직접 조립하는 도구가 실험적으로 켤 수 있게 필드는 남긴다.
    min_reward_to_risk: float = 0.0
    #: 스타일별 **무장되는 스톱 폭**. S03 이전에는 ``style_base_r / target_notional_fraction``
    #: (= 위험 비율이 스톱을 정하던 구조)이었고, 그 값은 티어 배수(0.6~1.4)를 몰라 06 의 실제
    #: 스톱과 최대 ±40% 어긋났다(사전 지도 latent coupling 1). 이제 06 의 스톱은 **구조 무효화
    #: ∨ 왕복 비용 하한**이라 위험 비율·티어와 무관하므로, 그 오차의 뿌리 자체가 사라졌다 —
    #: 티어 반영으로 패치하는 대신 결합을 제거했다. 비어 있으면 RR 항이 0 이 되어 수수료 하한만
    #: 남는다(프로덕션 기본).
    stop_fraction_by_style: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (
            not math.isfinite(self.round_trip_fee_fraction)
            or not 0 <= self.round_trip_fee_fraction < 1
        ):
            raise ValueError("round_trip_fee_fraction must be finite and in [0, 1)")
        if (
            not math.isfinite(self.max_cost_to_reward)
            or not 0 < self.max_cost_to_reward <= 1
        ):
            raise ValueError("max_cost_to_reward must be finite and in (0, 1]")
        if (
            isinstance(self.latency_leg_cost_fraction, bool)
            or not math.isfinite(self.latency_leg_cost_fraction)
            or not 0 <= self.latency_leg_cost_fraction < 1
        ):
            # 음수면 지연이 **수익**이 되어 거부 하한을 조용히 낮춘다(06 의 같은 이름 필드와
            # 동일한 이유 — ``RiskLimits.latency_leg_cost_fraction``).
            raise ValueError("latency_leg_cost_fraction must be finite and within [0, 1)")
        if (
            isinstance(self.min_reward_to_risk, bool)
            or not math.isfinite(self.min_reward_to_risk)
            or self.min_reward_to_risk < 0
        ):
            # 음수는 하한을 **낮추는** 값이 되어 게이트를 조용히 뒤집는다. 0 은 명시적 비활성.
            raise ValueError("min_reward_to_risk must be finite and non-negative")
        stops = {}
        for raw_style, value in self.stop_fraction_by_style.items():
            style = str(raw_style).strip()
            if not style:
                raise ValueError("stop fraction style must be non-empty")
            if style in stops:
                raise ValueError("duplicate normalized stop fraction style")
            if isinstance(value, bool) or not math.isfinite(value) or not 0 <= value < 1:
                # 1 이상은 스톱이 진입가 전체를 먹는다는 뜻이라 기하가 성립하지 않는다
                # (06 도 ``0 < stop_fraction < 1`` 밖을 ``notional_policy_unusable`` 로 거부한다).
                raise ValueError("stop fraction must be finite and in [0, 1)")
            stops[style] = float(value)
        object.__setattr__(self, "stop_fraction_by_style", MappingProxyType(stops))

    def __hash__(self) -> int:
        # frozen dataclass 의 자동 해시는 필드 튜플을 해시하는데 매핑은 해시 불가라 TypeError 가
        # 된다. 정규화된 (스타일, 스톱) 쌍으로 대신한다 — 이 정책은 값 객체이므로 해시 가능해야
        # 딕셔너리 키·캐시 어디에 놓아도 안전하다.
        return hash(
            (
                self.round_trip_fee_fraction,
                self.latency_leg_cost_fraction,
                self.max_cost_to_reward,
                self.min_reward_to_risk,
                tuple(sorted(self.stop_fraction_by_style.items())),
            )
        )

    @property
    def round_trip_cost_fraction(self) -> float:
        """왕복 집행 비용 = 수수료 + 양 다리 지연 (06 ``RiskLimits.round_trip_cost_fraction`` 과 동일)."""
        return self.round_trip_fee_fraction + 2.0 * self.latency_leg_cost_fraction

    @property
    def cost_rates(self) -> RoundTripCostRates:
        """이 정책이 가리키는 다리별 요율 — 06 이 먹는 것과 **같은 값 계약**."""
        return RoundTripCostRates.from_round_trip(
            round_trip_fee_fraction=self.round_trip_fee_fraction,
            latency_leg_fraction=self.latency_leg_cost_fraction,
        )

    def min_cost_recovery_reward_fraction_for(self, side: Side) -> float:
        """**손익분기** 하한 = 목표가 왕복 비용을 정확히 갚는 수익률 (방향별).

        06 의 유일한 배제 조건(``net_reward > 0``)과 **같은 함수**를 부른다 — 04 의 거부·선택과
        06 의 승인이 한 부등식을 읽는 것이 S03 의 정의다. LONG/SHORT 이 다른 이유는 진입가가
        분모이기 때문이며, 첫 판이 LONG 식을 SHORT 에 그대로 쓴 것이 Codex REFUTE R2 항목 3 의
        반례(진입 100 · 목표 99.88: 06 순보상 +0.000072 통과, 04 거부)였다.
        """
        return min_cost_recovery_reward_fraction(side=side, rates=self.cost_rates)

    def min_target_reward_fraction_for(
        self, side: Side, style: Optional[str] = None
    ) -> float:
        """``side``/``style`` 의 목표 하한 = max(손익분기 하한, RR 하한 × 그 스타일의 무장 스톱).

        프로덕션에서 ``min_reward_to_risk`` 는 0 이므로 **손익분기 하한 하나**다(§15.2 강등). RR
        항은 직접 조립하는 실험 도구만 켜고, 모르는 스타일(또는 ``None``)은 에러가 아니라 그 항이
        0 이 되는 경로다. 여기에 **임의 배수는 없다** — 옛 ``fee / 0.33`` 은 삭제됐다
        (Codex REFUTE R2 항목 1: 선택 경로의 그 배수가 실제 진입을 DEFER 로 막고 있었다).
        """
        floor = self.min_cost_recovery_reward_fraction_for(side)
        if not self.min_reward_to_risk or style is None:
            return floor
        stop_fraction = self.stop_fraction_by_style.get(str(style).strip(), 0.0)
        return max(floor, self.min_reward_to_risk * stop_fraction)


DEFAULT_STRUCTURAL_TARGET_POLICY = StructuralTargetPolicy()


def target_reward_fraction(
    *, entry_price: float, target_near_edge: float, side: Side
) -> float:
    """Signed reward fraction from an adverse entry price to the target's near edge."""
    if not math.isfinite(entry_price) or entry_price <= 0:
        return float("-inf")
    if not math.isfinite(target_near_edge) or target_near_edge <= 0:
        return float("-inf")
    distance = (
        target_near_edge - entry_price
        if side is Side.LONG
        else entry_price - target_near_edge
    )
    return distance / entry_price


def add_rung_reward_fraction(
    *, entry_near_edge: float, add_price: float, side: Side
) -> float:
    """Conservative fractional price improvement earned by a planned pullback ADD rung."""
    if not math.isfinite(entry_near_edge) or entry_near_edge <= 0:
        return float("-inf")
    if not math.isfinite(add_price) or add_price <= 0:
        return float("-inf")
    distance = (
        entry_near_edge - add_price
        if side is Side.LONG
        else add_price - entry_near_edge
    )
    return distance / entry_near_edge


def target_clears_cost(
    level: Level,
    *,
    reference: float,
    side: Side,
    policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
    style: Optional[str] = None,
) -> bool:
    """``level`` 이 ``reference`` 에서 그 ``style`` 의 하한만큼 떨어져 있는가.

    거리는 목표 밴드의 **가까운 쪽 끝**으로 잰다(LONG 은 ``lo``, SHORT 은 ``hi``) — 밴드 안 아무
    가격에서나 체결될 수 있으므로 중심(``mid``)으로 재면 실제로는 하한 안쪽에서 체결되는 목표를
    통과시키게 된다. 보수적인 끝을 쓰는 것은 ``runner_trail_stop`` 이 앵커로 밴드의 보수적 끝을
    쓰는 것과 같은 규칙이다.

    하한은 **손익분기**(왕복 비용을 정확히 갚는 수익률)이며 방향별로 다르다. ``style`` 은 무기의
    manifest 스타일(scalp/day/swing)로, 실험용 RR 항이 켜져 있을 때만 하한을 올린다
    (``min_target_reward_fraction_for`` 참조 — 프로덕션에서는 손익분기 하한 하나).
    """
    edge = level.lo if side is Side.LONG else level.hi
    return target_reward_fraction(
        entry_price=reference,
        target_near_edge=edge,
        side=side,
    ) > policy.min_target_reward_fraction_for(side, style)


def nearest_target_clearing_cost(
    candidates: Iterable[Level],
    *,
    reference: float,
    side: Side,
    policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
    style: Optional[str] = None,
) -> Optional[Level]:
    """진입 너머 후보 중 **하한을 넘는 가장 가까운** 레벨. 없으면 ``None``.

    ``candidates`` 는 각 무기가 이미 방향으로 거른 목록이다(무기마다 진입 밴드 기준이 조금씩
    다르므로 그 필터는 무기가 계속 소유한다) — 이 프리미티브는 **비용 하한과 근접순 선택**이라는
    공통 규칙만 SSOT 로 가져간다.

    ``reference`` 는 거리를 재는 기준 가격(보통 진입 밴드의 목표 쪽 끝). 하한은 06 의 배제 조건과
    **같은 손익분기 부등식**이므로, 여기서 걸러지는 목표는 06 도 통과시키지 못한다 — 04 가 06 보다
    빡빡해질 수 없다. ``style`` 은 실험용 RR 항에만 쓰인다(프로덕션 0). ``None`` 반환은 새 실패
    모드가 아니라 기존 "목표 없음" 경로와 동일하게 다뤄야 한다.
    """
    qualified = [
        level
        for level in candidates
        if target_clears_cost(
            level,
            reference=reference,
            side=side,
            policy=policy,
            style=style,
        )
    ]
    if not qualified:
        return None
    key = (
        (lambda level: (level.lo, level.id))
        if side is Side.LONG
        else (lambda level: (-level.hi, level.id))
    )
    return min(qualified, key=key)


__all__ = [
    "add_rung_reward_fraction",
    "DEFAULT_STRUCTURAL_TARGET_POLICY",
    "StructuralTargetPolicy",
    "nearest_target_clearing_cost",
    "target_clears_cost",
    "target_reward_fraction",
]
