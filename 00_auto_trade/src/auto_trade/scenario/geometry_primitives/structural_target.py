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
  * ``RiskLimits.max_entry_cost_r`` 게이트 (risk/engine.py:215) — ``fee / stop_fraction`` 즉
    **스톱** 거리만 검사한다. 목표는 아무리 가까워도 통과한다.

## 임계의 유도 (새 상수 0개 — 기존 불변식의 대칭 적용)

``RiskLimits.max_entry_cost_r = 0.33`` 의 주석이 그 뜻을 이미 정의한다:
*"왕복비용이 감수한 리스크의 1/3 을 넘을 수 없다 (= 스톱 ≥ 왕복수수료의 3배)"*.
같은 문장을 **보상 쪽**에 그대로 적용한다 — 왕복비용은 노리는 보상의 1/3 을 넘을 수 없다:

    min_target_fraction = round_trip_fee_fraction / max_entry_cost_r
                        = 0.0010 / 0.33
                        = 0.3030%

지어낸 값이 아니라 이미 라이브에서 손실 82% 를 제거한 것으로 검증된 상수를 대칭 재사용한 것이다.
``manage/payoff.py`` 의 ``noise_floor_distance`` 비용 반이 같은 형태(비용 × 1/0.33)인 것은 우연이
아니다 — 둘 다 "비용이 지워버리는 크기"라는 하나의 물리량이다. 다만 **스톱 쪽은 수수료가 아니라
왕복 총비용(수수료 + 양 레그 지연 슬리피지)을 쓰므로 값이 이쪽보다 크다**(2026-07-26 FEE-1):
스톱은 실제로 그 비용을 치르고 나가야 하고, 목표 하한은 집행 tail 을 04 feasibility 가 따로
소유하므로 여기서 이중 계상하지 않는다. 리스크 쪽·보상 쪽·스톱 쪽이 한 수수료 SSOT 를 쓴다.

**문헌 교차검증 (2026-07-26 조사).** 최적 집행 이론에서 최적점의 비용/알파 비는 선형 임팩트에서
1/2, 제곱근 임팩트에서 2/3 다 — 즉 **알파 ≥ 2 × 비용**이 이론 하한이다("The Cost of Misspecifying
Price Impact", arXiv:2306.00599 · 계보 = Gârleanu & Pedersen, JF 68(6) 2013). 왕복 0.10% 에 적용하면
문헌 하한 = **0.20%**. 우리 0.3030% 는 그 위에 1.5 배 여유를 둔 값이다(수수료가 오르면 하한도 같은
비율로 따라 오르므로 이 1.5 배 여유는 요율과 무관하게 보존된다).
주의 — **"목표 ≥ 왕복수수료 3배"라는 고정 배수의 1차 출처는 조사 범위에서 발견되지 않았다.** 학계
표준 형태는 고정 배수가 아니라 break-even transaction cost 역산(Novy-Marx & Velikov, RFS 29(1) 2016)
이며, 같은 논문이 비용 완화의 최선책으로 꼽은 "buy/hold spread"(진입 문턱 > 유지 문턱)가 곧 우리
``max_entry_cost_r`` 게이트의 형태다. 그러므로 0.33 은 문헌 최적(0.50) 대비 1.5 배 보수적이며 완화할
근거가 없다. 여기서 문헌이 지지하는 것은 **"비용/엣지 상한이 상수"라는 형태**이지 특정 배수가 아니다.

## 거부가 아니라 **다음 목표로 밀기**

하한 미달이면 시나리오를 죽이는 것이 정답이 아니다(진입 고사). 후보 목록에서 하한을 넘는 **가장
가까운** 레벨로 목표를 민다. 위 실측에서 12면 중 10면이 더 먼 유효 후보를 갖고 있었다
(예: BTC LONG 3m@0.001% → 4h@0.591%). 하한을 넘는 후보가 하나도 없을 때만 ``None`` 을 돌려주고,
그때는 각 무기의 기존 ``BlueprintCannotMaterialize`` 경로가 그대로 동작한다 — 새 실패 모드가 아니다.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional

from auto_trade.levels.models import Level
from auto_trade.strategy.models import Side

# 층 역전 금지 (2026-07-26 실사고). ``RiskLimits`` 를 여기서 직접 import 하면
# ``scenario -> risk -> entry -> scenario`` 순환이 생긴다. 따라서 이 모듈은 작은 값 계약만 소유하고,
# composition root가 실제 런타임 fee/max-cost를 한 번 해석한 뒤 ``StructuralTargetPolicy`` 로 주입한다.
# 아래 기본값은 직접 조립하는 순수 단위테스트/도구의 호환 기본이며, 프로덕션 bootstrap은 이 기본에
# 의존하지 않는다. 기본값 항등식과 런타임 override 전파는 각각 테스트로 잠근다.
# = app.fees.DEFAULT_TAKER_FEE_RATE (0.0005) x 2 sides. 수수료만 — 지연 슬리피지는 여기 더하지
# 않는다(집행 tail = 04 feasibility 소유, 이중 계상 금지).
_ROUND_TRIP_FEE_FRACTION = 0.0010
_MAX_ENTRY_COST_R = 0.33


@dataclass(frozen=True)
class StructuralTargetPolicy:
    """Scenario-layer economic geometry injected from the composition root.

    The scenario layer deliberately does not import ``RiskLimits`` or ``RuntimeConfig``.  The
    composition root resolves those owners once and passes their actual values down through this
    small immutable contract, so a runtime fee override cannot fork target selection from 06.
    """

    round_trip_fee_fraction: float = _ROUND_TRIP_FEE_FRACTION
    max_cost_to_reward: float = _MAX_ENTRY_COST_R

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

    @property
    def min_target_reward_fraction(self) -> float:
        return self.round_trip_fee_fraction / self.max_cost_to_reward


DEFAULT_STRUCTURAL_TARGET_POLICY = StructuralTargetPolicy()
MIN_TARGET_REWARD_FRACTION = (
    DEFAULT_STRUCTURAL_TARGET_POLICY.min_target_reward_fraction
)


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
) -> bool:
    """``level`` 이 ``reference`` 에서 비용 하한만큼 떨어져 있는가.

    거리는 목표 밴드의 **가까운 쪽 끝**으로 잰다(LONG 은 ``lo``, SHORT 은 ``hi``) — 밴드 안 아무
    가격에서나 체결될 수 있으므로 중심(``mid``)으로 재면 실제로는 하한 안쪽에서 체결되는 목표를
    통과시키게 된다. 보수적인 끝을 쓰는 것은 ``runner_trail_stop`` 이 앵커로 밴드의 보수적 끝을
    쓰는 것과 같은 규칙이다.
    """
    edge = level.lo if side is Side.LONG else level.hi
    return target_reward_fraction(
        entry_price=reference,
        target_near_edge=edge,
        side=side,
    ) >= policy.min_target_reward_fraction


def nearest_target_clearing_cost(
    candidates: Iterable[Level],
    *,
    reference: float,
    side: Side,
    policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
) -> Optional[Level]:
    """진입 너머 후보 중 **비용 하한을 넘는 가장 가까운** 레벨. 없으면 ``None``.

    ``candidates`` 는 각 무기가 이미 방향으로 거른 목록이다(무기마다 진입 밴드 기준이 조금씩
    다르므로 그 필터는 무기가 계속 소유한다) — 이 프리미티브는 **비용 하한과 근접순 선택**이라는
    공통 규칙만 SSOT 로 가져간다.

    ``reference`` 는 거리를 재는 기준 가격(보통 진입 밴드의 목표 쪽 끝). ``None`` 반환은 새 실패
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
    "MIN_TARGET_REWARD_FRACTION",
    "StructuralTargetPolicy",
    "nearest_target_clearing_cost",
    "target_clears_cost",
    "target_reward_fraction",
]
