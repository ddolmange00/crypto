"""진입 위치 × 구조 정합 — **전 무기 공통 단일 게이트** (U12, 2026-09-13).

## 왜 이 파일이 생겼나 (실사고)

대표님 2026-09-13: *"왜 방금처럼 솔라나가 거기서 추격숏을 들어간건지. 아무리봐도 지지구간
여러번 리테스트하고 반등 나올때 롱 들어가고 직전 저점에 스탑 걸고 롱칠 자리인데."*

실측 재구성(SOLUSDT 2026-09-13 13:30:39Z, `scenario-71abbf88b646ac2bc2b7`):

* 3m 테이프는 12:36~13:30 사이 99.47~99.52 를 다섯 번 찍고 매번 되돌렸다.
* 그 순간 레벨북의 **지지는 97.35(4h swing) 하나**였다 — 2.18% 아래. 3m/15m 다중-터치
  수평선을 만드는 생산자가 없었기 때문이다(``levels/book._publishes_swing`` 이 SWING 계보를
  H1 이상으로 제한, VPVR 은 거래량 봉우리만 본다).
* RF3 는 진입 99.50 · 스톱 99.803(1.30×ATR15m) · 목표 **97.35** 로 숏을 냈다. 명목 보상/위험
  7.1:1 로 보이지만 실제로는 **막 버틴 바닥 위에서 판 것**이고, 13:45 에 스톱이 맞았다
  (실현 **−1.329R**, `shadow_account_fills`).

전수 감사 결과(19 무기 × 6 항목, 같은 슬라이스 보고서): **진입 시점에 "반대 구조까지 얼마나
비어 있나"를 보는 코드가 파이프라인 어디에도 없었다.** 19 무기 중 3 개(A/B/S)만 레벨북 S/R 을
진입 판정에 쓰고, 그 셋조차 "여유"를 재지 않는다. 비슷한 술어는 08 관리
(``manage/barrier_facts._room_ok``)에만 있고 그것은 피라미딩/트레일용이라 진입에 닿지 않는다.

## 이 게이트가 묻는 것 (셋, 전부 진입 좌표 하나로 잰다)

0. **degenerate stop** — 스톱 거리가 아래 손익분기 거리보다도 짧으면 좌표 자체가 성립하지
   않는다(노이즈 한 틱이 논지를 죽이고, 06 은 그 거리를 그대로 수량 분모로 쓴다).
1. **runway** — 가려는 방향의 첫 반대 구조가, 이 트레이드가 **왕복 비용을 갚는 데 필요한
   거리**보다 가까우면, 그 트레이드는 아직 깨지지 않은 구조를 깨야만 손익분기에 닿는다.
   하한은 상수가 아니라 이 층이 이미 소유한 손익분기 식에서 파생한다(``room_floor``).
   **스톱 거리가 아니다** — 초판 주석이 그렇게 적었고 코드는 처음부터 손익분기 거리를
   비교했다(2렌즈 REFUTE 가 동시에 지적, 주석을 코드에 맞춘다).
2. **held counter structure** — **실제로 되돌린** 다중-터치 수평선에 **닿은 채로** 내는
   역방향 진입. 근접 허용이 0.0 이라 이 검사는 runway 하한의 부분집합이고, 따라서
   **거절 건수를 늘리지 않는다** — 같은 거절에 더 정확한 사유를 붙일 뿐이다.
3. **location_rule** — 각 무기가 "내 진입을 받쳐 주는 구조가 **레벨북 안에 있는가**"를 선언한다
   (``ScenarioBlueprint.location_rule``). 있다고 선언한 무기(A/B/S)는 진입 근처에 그 구조가
   실제로 있어야 한다.

## 왜 04 인가 (03 도 06 도 아니고)

레벨북과 최종 진입/스톱 좌표가 **동시에** 손에 있는 유일한 층이다. 03 은 좌표 확정 전이고
(스톱이 없으니 R 로 잴 자가 없다), 06 은 무기별 좌표를 이미 자기 사이징 좌표로 바꾼 뒤다.
그리고 ``materialize_scenario`` 는 "어떤 경로로 만들어졌든 모든 후보가 지나는 한 관문"이라
``scenario/geometry.validate_scenario_geometry`` 가 비용 하한을 거기 둔 것과 같은 이유가
그대로 적용된다 — 무기마다 얹으면 20 번째 무기가 또 우회한다(§3-K).

## 거절만 있고 강등이 없는 이유 (정직 표기)

강등(엣지 페널티)을 실을 자리가 이 슬라이스 경계 안에 없다: ``EdgeEstimate`` 는 09 보정이
만들고, 후보에 측정치를 실으려면 ``infra/scenario_store`` 직렬화를 함께 고쳐야 하는데 그 파일은
이 작업의 금지 경계다. 소비자 없는 필드를 심는 것은 조용한 폴백과 같은 결함이므로(§3-O①)
**판정은 하나**로 두고, 측정치는 거절 사유 코드로 원장(``learn/scan_disposition``)에 남긴다.
후보가 통과한 쪽의 수치를 남기려면 직렬화 확장이 선행돼야 한다(후속 항목).

## 임계 (전부 ``# unverified initial`` — 근거와 회고 측정은 각 상수 주석에)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Tuple

from auto_trade.levels.models import LevelBook
from auto_trade.levels.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    TargetStructure,
    held_counter_levels,
    structure_ahead,
)
from auto_trade.scenario.blueprint import LocationRule
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    StructuralTargetPolicy,
)
from auto_trade.scenario.models import LegRole, ScenarioCandidate
from auto_trade.strategy.models import Side


#: **runway 하한은 상수가 아니라 유도값이다** — 이 층이 이미 소유한 손익분기 거리
#: (``StructuralTargetPolicy.min_cost_recovery_reward_fraction_for``, 06 의 ``net_reward > 0`` 과
#: 같은 함수)를 그대로 쓴다. 한 문장: *"가려는 방향의 첫 반대 구조가, 이 트레이드가 왕복 비용을
#: 갚는 데 필요한 거리보다 가까우면, 그 트레이드는 아직 깨지지 않은 구조를 깨야만 손익분기에
#: 닿는다."* 새 숫자를 만들지 않는 것이 핵심이다 — 임의 배수를 하나 두면 그 값이 곧 04 가 06
#: 보다 빡빡해지는 경로가 되고, ``structural_target`` 이 그 결합을 이미 금지했다(§S03).
#:
#: 회고 측정 (2026-09-13, 종료된 shadow 포지션 102 건 · 09-02~09-13 · 12 무기 혼합 ·
#: 포지션 R = ``learn/attribution`` SSOT ``Σ청산 net_pnl / Σ청산 initial_risk_cash``):
#: 기저 평균 **−0.359R**(승 32/102). 이 게이트 전체가 55 건을 걸렀고 걸린 쪽 **−0.481R**(승 12) ·
#: 통과 쪽 **−0.217R**(승 20).
#:
#: **이 숫자를 읽는 법(정직 표기 — 2렌즈 REFUTE 가 둘 다 지적)**: 차이 −0.264R, pooled sd 0.934,
#: se 0.186, **t = −1.42 (p ≈ 0.16) — 통계적으로 유의하지 않다.** 표본은 in-sample 이고 임계도
#: 같은 표본에서 스윕했다. 따라서 "게이트가 수익을 만든다"는 주장은 **하지 않는다**.
#: 읽을 수 있는 것은 딱 하나, **비교**다: 같은 게이트를 근거리 계보 **없이** 돌리면 55→40 건을
#: 거르면서 분리가 사라진다(−0.347R vs −0.366R). 즉 이 슬라이스에서 실제로 정보를 더한 것은
#: 임계가 아니라 **단기 다중-터치 수평선의 존재**다.

#: 되돌림 이력이 있는 다중-터치 수평선에 **닿은 채로** 반대 방향 진입을 내는가 — 근접 허용 거리
#: (스톱 배수). **0.0 = 밴드 안 또는 밴드 모서리**, 즉 "그 구조 위에 서 있다"는 명백한 경우만.
#:
#: **왜 0.0 인가(측정 근거)**: 0.5~1.5R 로 넓히면 회고 102 건 중 69~82 건이 걸리는데 걸린 쪽
#: 평균이 개선되지 않는다(0.5R: 69 건 −0.396R · 1.0R: 79 건 −0.439R · 1.5R: 82 건 −0.429R —
#: 전부 0.0R 의 55 건 −0.481R 보다 나쁘다). 즉 넓은 근접 금지는 스캘프 지평에서 **변별력이
#: 없다** — 그 시간대엔 1R 안에 다중-터치 수평선이 거의 항상 있다. 측정되지 않은 차단을 얹지
#: 않는다(§7-3 과차단 금지).
#:
#: 0.0 에서 이 검사는 runway 하한의 **부분집합**이므로 **거절 건수를 한 건도 늘리지 않는다**.
#: 남기는 것은 원장의 **정확한 진단**이다 — 회고에서 55 건 중 20 건이 이 사유로 갈렸고
#: (평균 −0.217R), 나머지 31 건의 "구조가 앞에 있다"(−0.625R)와는 다른 모집단이다.
#: 대표님이 지적한 구분("버틴 바닥 위에서 팔았다")이 사유 코드로 남는 것이 이 검사의 값이다.
HELD_COUNTER_PROXIMITY_RATIO = 0.0

#: ``AT_STRUCTURE`` 무기의 진입이 자기 구조에서 떨어져 있어도 되는 최대 거리(스톱 배수).
#:
#: **1.0 의 근거(``# unverified initial``)**: "구조에 붙어 있다"의 뜻은 그 구조가 스톱보다 가깝다는
#: 것이다 — 스톱보다 먼 구조는 트레이드가 죽고 난 뒤에나 닿는 좌표라 진입을 받치지 못한다.
#: A/B/S 는 셋 다 detector 가 레벨 밴드 안/직전 봉에서 터치·돌파를 확인하고 진입 좌표를 그 밴드에서
#: 만들므로 정상 경로에서 통과한다. 회고에서 이 사유 단독으로 걸린 것은 **102 건 중 4 건**이고
#: (평균 −0.681R, 승 0) 표본이 그만큼 작아 **효과를 주장하지 않는다** — 이것은 무기 선언과 실제
#: 좌표의 정합성 검사이지 수익성 필터가 아니다.
AT_STRUCTURE_TOLERANCE_RATIO = 1.0

#: 되돌림 증거 하한 — "닿은 봉"이 아니라 "되돌아 마감한 봉"의 수.
#: 1 = 최소 증거. ``levels/swing._MIN_TOUCHES_FOR_A_LINE`` (2, 선의 정의)와 짝을 이룬다:
#: 두 번 닿고 한 번은 되돌린 가격이라야 "버틴 자리"라고 부를 수 있다. 0 으로 두면 그냥 통과해
#: 버린 가격까지 세고, 2 이상은 회고에서 거절 집합을 거의 바꾸지 않았다(near ALL rej>=2: 82 건 vs
#: rej>=1: 83 건) — 근거 없이 증거 요건만 올리지 않는다.
MIN_HELD_REJECTIONS = 1

#: runway 하한의 **상대 항** 배수 — 하한은 ``max(손익분기 거리, m × 스톱 거리)`` 다(U12b).
#:
#: **왜 max 인가 (astra D accepted)**: 손익분기 거리 단독은 *비용*만 본다. 그러나 이 게이트가
#: 묻는 것은 **구조 여유**이고, 여유의 자연스러운 자는 그 트레이드가 **이미 선언한 거리**
#: (스톱)다 — 반대 구조가 스톱보다 가까우면 그 트레이드는 아직 깨지지 않은 구조를 깨야만
#: 1R 을 번다. 두 하한은 서로 다른 실패를 막으므로 **둘 다** 넘어야 한다: 비용 항은 스톱이
#: 넓은 스윙에서 물고, 상대 항은 스톱이 좁은 스캘프에서 문다.
#:
#: ``m = 1.0`` 은 ``# unverified initial`` 이다 — "1R 안에 못 깬 구조가 있으면 그 1R 은
#: 구조 돌파 베팅이다"라는 기하 주장이지 수익성 측정이 아니다. 회고에서 m 을 0.5/1.0/1.5 로
#: 움직였을 때 **추가로 거절되는 건수와 그 실현 R** 은 세션 보고서 §U12b-(d) 표에 있다.
#: 0.0 = 상대 항 비활성(비용 하한만) — 무기 기하만 보는 테스트가 쓰는 명시적 경로.
#:
#: **단위 주의(2렌즈 REFUTE F7 accepted)**: 이 배수가 곱해지는 것은 **가격 대비 분수**
#: (기본 요율에서 LONG 0.12007% · SHORT 0.11993%)이지 R 이 아니다. 스톱 0.30% 짜리 스캘프에서
#: 1.0 은 약 0.40R, 스톱 1.0% 짜리 스윙에서는 약 0.12R 을 뜻한다 — 같은 배수가 TF 마다 다른
#: R 이 되는 것이 의도다(수수료는 R 이 아니라 가격 거리이므로).
#:
#: 왜 다이얼로 노출하는가: (a) 회고 스윕(세션 보고서 §(d))이 이 하한을 움직였을 때 거절
#: 건수와 실현 R 분리가 어떻게 변하는지 재 놓았으므로 근거가 쌓이면 올릴 자리가 필요하고,
#: (b) **무기 기하 자체를 검증하는 기존 테스트**가 이 게이트를 끄고 스톱/목표 산술만 볼 수
#: 있어야 한다 — 그 테스트들의 픽스처 밴드는 가격의 2% 폭이라(자기 docstring 이 인정하는
#: 미산출 기하) 진입이 항상 밴드 안에 들어간다. 0.0 = 명시적 비활성이며, 그 선택은 호출부에
#: 사유와 함께 남는다(기본값이 조용히 꺼져 있는 것과 정반대).
ROOM_FLOOR_MULTIPLE = 0.0  # lead 2026-09-14 06:1x: m=1.0 rejected 82/103 in the U12b retro (kept -0.021R but 80% refusal); m=0 = cost floor only (54% refusal, sharpest separation -0.517 vs -0.188). Re-measure at n>=40 new closures.

#: 최소-스톱 하한에 곱하는 배수 — 하한은 ``m_stop × 손익분기 거리`` 다.
#:
#: ``1.0`` = 손익분기 거리 그대로(프로덕션). 이 검사는 임계가 아니라 **좌표 성립 여부**이므로
#: 올릴 근거가 따로 없다 — 손익분기보다 짧은 스톱은 어떤 배수를 곱하든 못 쓰는 좌표다.
#: 다이얼로 노출하는 이유는 하나뿐이다: **무기 기하만 검증하는 기존 테스트**가 이 검사를 명시적
#: 으로 끄고 스톱/목표 산술만 볼 수 있게 하기 위해서다(픽스처 밴드는 가격의 2% 폭이라 밴드 끝
#: 체결의 스톱이 늘 손익분기 안쪽이다). 0.0 = 선언된 비활성이며 호출부에 사유가 남는다.
MIN_STOP_FLOOR_MULTIPLE = 1.0


@dataclass(frozen=True)
class StructureLocationPolicy:
    """이 게이트의 임계 묶음 — 값 객체(주입 가능, 테스트가 갈아끼운다)."""

    room_floor_multiple: float = ROOM_FLOOR_MULTIPLE
    min_stop_floor_multiple: float = MIN_STOP_FLOOR_MULTIPLE
    held_counter_proximity_ratio: float = HELD_COUNTER_PROXIMITY_RATIO
    at_structure_tolerance_ratio: float = AT_STRUCTURE_TOLERANCE_RATIO
    min_held_rejections: int = MIN_HELD_REJECTIONS

    def __post_init__(self) -> None:
        for name in (
            "room_floor_multiple",
            "min_stop_floor_multiple",
            "held_counter_proximity_ratio",
            "at_structure_tolerance_ratio",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not math.isfinite(value) or value < 0:
                # 음수는 부등호를 조용히 뒤집고, 비유한은 전 후보를 거절한다. 0 = 명시적 비활성.
                raise ValueError(f"{name} must be finite and non-negative")
        if isinstance(self.min_held_rejections, bool) or self.min_held_rejections < 0:
            raise ValueError("min_held_rejections must be a non-negative count")


DEFAULT_STRUCTURE_LOCATION_POLICY = StructureLocationPolicy()


@dataclass(frozen=True)
class LegLocationVerdict:
    """**레그 하나**의 판독 — 잰 값까지 함께 돌려준다(판정을 재구성할 수 없으면 감사할 수 없다)."""

    leg_id: str
    reason: Optional[str]
    #: runway·backing 을 재는 기준가 = 그 레그 밴드의 **가장 불리한 끝**(LONG 상단/SHORT 하단).
    entry_reference: float
    #: 최소-스톱 검사의 기준가 = 밴드에서 **스톱에 가장 가까운 끝**(LONG 하단/SHORT 상단).
    #: 두 기준가가 다른 것이 의도다 — astra S2: 종전에는 최소 스톱 검사가 **최대** 스톱 거리를
    #: 보고 있어서, LONG 밴드 [100, 101] · 스톱 99.9999999 가 통과했다(밴드 하단 체결의 실제
    #: 스톱 거리는 1e-7 인데 게이트는 1.0000001 을 봤다).
    stop_reference: float
    #: 최악 체결 기준 R — 비율(runway/backing/held)의 자.
    stop_distance: float
    #: **가장 불리한 체결 좌표**의 스톱 거리 — 최소-스톱 검사만 이 값을 본다.
    min_stop_distance: float
    room_ratio: Optional[float]
    room_level_id: Optional[str]
    #: 이 레그의 runway 하한 = ``max(손익분기 거리, m × stop_distance)``, **가격 거리**(quote).
    required_room: float
    held_counter_count: int
    held_counter_level_id: Optional[str]
    backing_ratio: Optional[float]


@dataclass(frozen=True)
class StructureLocationVerdict:
    """후보 전체의 판정 = **모든 진입측 레그**의 판독 + 첫 실패.

    ``reason`` 이 ``None`` 이면 전 레그 통과다. 종전 판은 LEG1 만 봤고, astra 가 그 구멍을
    재현했다: LONG LEG1 [101, 101.1] · LEG2 [100, 100.01] · 스톱 99.5 · 장애물 [100.05, 100.11]
    · 목표 105 는 LEG1 기준으로 통과하지만 **LEG2 좌표로는 ``no_room``** 이다. 레그마다 자기
    좌표로 진입하므로 판정도 레그마다 해야 한다(ADD 도 리스크-증가 레그라 같은 관문을 지난다).
    """

    reason: Optional[str]
    #: 실패한 레그(통과면 LEG1). 사유 코드와 짝이라 원장에서 "어느 다리가 막혔나"가 남는다.
    leg_id: str
    legs: Tuple[LegLocationVerdict, ...]

    @property
    def _decisive(self) -> Optional[LegLocationVerdict]:
        for leg in self.legs:
            if leg.leg_id == self.leg_id:
                return leg
        return self.legs[0] if self.legs else None

    def _read(self, name: str, default):
        leg = self._decisive
        return default if leg is None else getattr(leg, name)

    # 판정한 레그의 값을 그대로 노출한다 — 소비자·테스트가 "이 판정이 무엇을 보고 났나"를
    # 레그 목록을 뒤지지 않고 읽게 한다(레그별 상세는 ``legs``).
    @property
    def entry_reference(self) -> float:
        return self._read("entry_reference", float("nan"))

    @property
    def stop_distance(self) -> float:
        return self._read("stop_distance", float("nan"))

    @property
    def min_stop_distance(self) -> float:
        return self._read("min_stop_distance", float("nan"))

    @property
    def room_ratio(self) -> Optional[float]:
        return self._read("room_ratio", None)

    @property
    def room_level_id(self) -> Optional[str]:
        return self._read("room_level_id", None)

    @property
    def required_room(self) -> float:
        return self._read("required_room", float("nan"))

    @property
    def held_counter_count(self) -> int:
        return self._read("held_counter_count", 0)

    @property
    def held_counter_level_id(self) -> Optional[str]:
        return self._read("held_counter_level_id", None)

    @property
    def backing_ratio(self) -> Optional[float]:
        return self._read("backing_ratio", None)


#: 거절 사유 코드 접두사. 원장(``learn/scan_disposition``)과 테스트가 같은 문자열을 읽으므로
#: 생산자인 이 모듈이 SSOT 다(``materializer.PASSIVE_OBSERVE_CODE`` 와 같은 규율).
STRUCTURE_CONFLICT_PREFIX = "structure_conflict"
NO_ROOM_CODE = f"{STRUCTURE_CONFLICT_PREFIX}:no_room"
HELD_COUNTER_CODE = f"{STRUCTURE_CONFLICT_PREFIX}:held_counter_structure"
NO_BACKING_CODE = f"{STRUCTURE_CONFLICT_PREFIX}:no_backing_structure"
#: 스톱 거리가 손익분기 거리보다 짧다 = 좌표가 성립하지 않는다.
#:
#: 왜 구조 판정과 한 파일인가: 06 은 ``armed_stop = invalidation_price`` 를 **그대로** 쓰고
#: 하한을 두지 않는다(``risk/economic_geometry.py`` 실확인) — 퇴화한 무효화선은 그대로
#: 수량 분모(``risk_per_unit_quote = |sizing_entry - armed_stop|``)가 된다. 이 결함은 원래
#: 폭 0 밴드(같은 가격에 두 번 터치)에서만 닿는 좁은 경로였는데, 이 슬라이스가 얇은 근거리
#: 밴드를 진입 앵커로 만들면서 도달 가능성이 올라갔다(2렌즈 REFUTE S1). 무기 하나가 아니라
#: 19 무기 전부가 지나는 이 관문에서 클래스째 닫는다(§3-K).
DEGENERATE_STOP_CODE = f"{STRUCTURE_CONFLICT_PREFIX}:degenerate_stop"


#: 게이트가 판정하는 레그 = **리스크를 늘리는 진입측 레그 전부**. ADD 도 06 승인을 거쳐
#: 포지션을 키우므로 같은 관문을 지나야 한다(astra S1).
_ENTRY_LEG_ROLES = (LegRole.LEG1, LegRole.LEG2, LegRole.ADD)


def _references(side: Side, band) -> Tuple[float, float]:
    """``(runway 기준가, 최소-스톱 기준가)``.

    runway 는 **가장 불리한 체결**에서 잰다(LONG 밴드 상단 — 위 저항이 그만큼 가깝고 아래 지지가
    그만큼 멀다: 양쪽 모두 보수적). 최소-스톱은 **스톱에 가장 가까운 끝**에서 잰다(LONG 밴드
    하단) — 그 좌표에서 체결되면 실제 R 이 가장 작기 때문이다. 두 질문이 다르므로 두 기준가가
    다르고, 하나로 합치면 둘 중 하나는 반드시 틀린다(astra S2).
    """
    return (band.high, band.low) if side is Side.LONG else (band.low, band.high)


def _target_structures(candidate: ScenarioCandidate) -> Tuple[TargetStructure, ...]:
    return tuple(
        TargetStructure(anchor_id=target.anchor_id, reference=target.band.reference)
        for target in candidate.payoff.targets
    )


def _anchor_ids(candidate: ScenarioCandidate) -> frozenset:
    """이 후보가 **자기 진입 좌표로 삼은** 레벨 id 들 — 장애물 집합에서 제외된다.

    id 로 확인하는 것이 핵심이다. 종전에는 "거리 0 의 반대 역할 레벨"을 통째로 지웠는데, 그러면
    이 후보와 아무 상관 없는 구조까지 함께 사라졌다(astra S1).
    """
    return frozenset(
        leg.anchor_id
        for leg in candidate.legs
        if leg.role in _ENTRY_LEG_ROLES and leg.anchor_id
    )


def _assess_leg(
    leg,
    candidate: ScenarioCandidate,
    level_book: LevelBook,
    *,
    location_rule: LocationRule,
    target_policy: StructuralTargetPolicy,
    policy: StructureLocationPolicy,
    targets: Tuple[TargetStructure, ...],
    anchor_ids: frozenset,
) -> LegLocationVerdict:
    boundary = candidate.invalidation.boundary
    runway_reference, stop_reference = _references(candidate.side, leg.band)
    stop_distance = abs(boundary - runway_reference)
    min_stop_distance = abs(boundary - stop_reference)
    cost_floor = (
        target_policy.min_cost_recovery_reward_fraction_for(candidate.side)
        * runway_reference
    )
    empty = LegLocationVerdict(
        leg.leg_id, None, runway_reference, stop_reference, stop_distance,
        min_stop_distance, None, None, cost_floor, 0, None, None,
    )
    if (
        not math.isfinite(runway_reference)
        or runway_reference <= 0
        or not math.isfinite(stop_distance)
        or stop_distance <= 0
    ):
        # 잴 수 없는 좌표는 ``validate_scenario_geometry`` 가 이미 거절한 기하 위반이다 —
        # 여기서 또 죽이면 같은 결함이 두 사유 코드로 갈려 퍼널 진단이 오염된다.
        return empty

    side = "long" if candidate.side is Side.LONG else "short"
    opposite = "short" if candidate.side is Side.LONG else "long"
    room_floor = max(cost_floor, policy.room_floor_multiple * stop_distance)

    ahead = structure_ahead(
        level_book, side=side, price=runway_reference, targets=targets,
        min_timeframe=STRUCTURAL_MIN_TIMEFRAME, anchor_ids=anchor_ids,
    )
    held = held_counter_levels(
        level_book, side=side, price=runway_reference,
        max_distance=policy.held_counter_proximity_ratio * stop_distance,
        min_rejections=policy.min_held_rejections, targets=targets,
        min_timeframe=STRUCTURAL_MIN_TIMEFRAME, anchor_ids=anchor_ids,
    )
    # 받침 질의에는 ``anchor_ids`` 를 **넘기지 않는다**. 앵커는 "내 앞을 막는 것"에서는 빠져야
    # 하지만 "나를 받치는 것"에서는 **바로 그것**이다 — 둘을 같은 제외 목록으로 다루면
    # ``AT_STRUCTURE`` 무기가 자기 앵커 위에 서 있는데도 ``no_backing_structure`` 로 죽는다
    # (A_pullback LONG 이 SUPPORT 앵커에서 그렇게 됐다).
    backing = structure_ahead(
        level_book, side=opposite, price=runway_reference, targets=targets,
        min_timeframe=STRUCTURAL_MIN_TIMEFRAME, require_held_at_zero=False,
    )
    room_ratio = None if ahead is None else ahead.distance / stop_distance
    backing_ratio = None if backing is None else backing.distance / stop_distance

    reason: Optional[str] = None
    # 순서 = **진단의 정보량** 순이지 심각도 순이 아니다(넷 다 같은 DEFER 를 낸다). 구조 충돌이
    # 먼저인 이유는 대표님이 물은 질문이 그것이고, 원장에서 "왜 안 들어갔나"의 답이 되기
    # 때문이다. 퇴화 좌표는 뒤에 둔다 — 구조 충돌이 동시에 참이면 그쪽이 더 많은 것을 말한다.
    # 순서 의존성은 없다: 앞의 둘은 ``stop_distance``(최악 체결 R)를 자로 쓰고 퇴화 검사는
    # ``min_stop_distance``(스톱에 가장 가까운 끝)를 보는 **다른 양**이다.
    if held:
        reason = HELD_COUNTER_CODE
    elif ahead is not None and ahead.distance < room_floor:
        reason = NO_ROOM_CODE
    elif (
        leg.role is not LegRole.ADD
        and min_stop_distance < policy.min_stop_floor_multiple * cost_floor
    ):
        # 밴드에서 스톱에 가장 가까운 끝의 스톱 거리가 손익분기 거리보다 짧다 = 그 좌표에서
        # 체결되면 노이즈 한 틱이 논지를 죽인다. 상대 항(m × stop)을 여기 쓰지 않는 것은
        # 순환이기 때문이다(재는 대상이 곧 자).
        #
        # **ADD 는 제외한다**: 사다리 rung 은 설계상 무효화선 **바로 위**에 놓인다
        # (``ladder.LadderConfig.boundary_margin_frac`` = 0.15 — rung 과 스톱 사이 간격이
        # 좁은 것이 그 rung 의 정의다). 같은 잣대를 대면 사다리를 가진 무기가 통째로 죽는다.
        # 남는 질문("rung 자신의 R 이 작으면 그 rung 의 수량이 커진다")은 **06 ADD 레인의
        # 사이징 소관**이고 이 슬라이스의 경계 밖이다 — 세션 보고서 §U12b-(f) 에 열어 둔다.
        reason = DEGENERATE_STOP_CODE
    elif (
        leg.role is LegRole.LEG1
        and location_rule is LocationRule.AT_STRUCTURE
        and (backing_ratio is None or backing_ratio > policy.at_structure_tolerance_ratio)
    ):
        # **LEG1 에만** 건다. 이 검사는 "이 무기가 선언한 대로 구조 위에서 진입하는가"라는
        # **셋업 정체성** 질문이고, 그 정체성은 첫 진입이 정한다. LEG2·ADD 는 구조에서 떨어진
        # 되돌림 좌표에 놓이는 것이 **정상**이라(사다리 rung 은 정의상 진입 아래/위다) 같은
        # 잣대를 대면 사다리를 가진 무기가 통째로 죽는다(A_pullback ADD 실측 회귀).
        # 나머지 세 검사(퇴화 스톱·버틴 구조·runway)는 레그마다 자기 좌표로 걸린다.
        reason = NO_BACKING_CODE

    return LegLocationVerdict(
        leg_id=leg.leg_id,
        reason=reason,
        entry_reference=runway_reference,
        stop_reference=stop_reference,
        stop_distance=stop_distance,
        min_stop_distance=min_stop_distance,
        room_ratio=room_ratio,
        room_level_id=None if ahead is None else ahead.level.id,
        required_room=room_floor,
        held_counter_count=len(held),
        held_counter_level_id=None if not held else held[0].level.id,
        backing_ratio=backing_ratio,
    )


def assess_structure_location(
    candidate: ScenarioCandidate,
    level_book: LevelBook,
    *,
    location_rule: LocationRule,
    target_policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
    policy: StructureLocationPolicy = DEFAULT_STRUCTURE_LOCATION_POLICY,
) -> StructureLocationVerdict:
    """이 후보의 **모든 진입측 레그**가 근처 구조와 충돌하는가 — 잰 값과 사유를 함께 돌려준다.

    순수 함수다(입출력 외 상태 없음). 던지지 않는 이유: 호출부(04 물질화 경계)가 이미
    ``BlueprintCannotMaterialize`` 어휘를 갖고 있고, 회고 분석은 **거절하지 않고 재기만** 해야
    하므로 판정과 집행을 분리해 둔다.
    """
    if not isinstance(location_rule, LocationRule):
        raise TypeError("location_rule must be a LocationRule")
    if not isinstance(target_policy, StructuralTargetPolicy):
        raise TypeError("target_policy must be a StructuralTargetPolicy")
    targets = _target_structures(candidate)
    anchor_ids = _anchor_ids(candidate)
    legs = tuple(
        _assess_leg(
            leg, candidate, level_book,
            location_rule=location_rule, target_policy=target_policy, policy=policy,
            targets=targets, anchor_ids=anchor_ids,
        )
        for leg in candidate.legs
        if leg.role in _ENTRY_LEG_ROLES
    )
    if not legs:
        return StructureLocationVerdict(None, "", ())
    failing = next((leg for leg in legs if leg.reason is not None), None)
    return StructureLocationVerdict(
        reason=None if failing is None else failing.reason,
        leg_id=(failing or legs[0]).leg_id,
        legs=legs,
    )


__all__ = [
    "AT_STRUCTURE_TOLERANCE_RATIO",
    "DEFAULT_STRUCTURE_LOCATION_POLICY",
    "DEGENERATE_STOP_CODE",
    "HELD_COUNTER_CODE",
    "HELD_COUNTER_PROXIMITY_RATIO",
    "LocationRule",
    "MIN_HELD_REJECTIONS",
    "MIN_STOP_FLOOR_MULTIPLE",
    "ROOM_FLOOR_MULTIPLE",
    "NO_BACKING_CODE",
    "NO_ROOM_CODE",
    "STRUCTURE_CONFLICT_PREFIX",
    "LegLocationVerdict",
    "StructureLocationPolicy",
    "StructureLocationVerdict",
    "assess_structure_location",
]
