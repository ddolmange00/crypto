"""ManagementPlaybook — 전략별 사전 선언 포지션관리 매뉴얼 (대표님 확정 2026-08-01).

> "포지션관리는 그냥 정해진 시나리오 안에서 돌아가게 — 따로 도는게 아니라 그 전략에 맞는
> 메뉴얼을 받아서. 너무 동적인거 조기청산 조기익절 이딴거 다 가져다 버리고." (Goal §0)

계약:
* 매뉴얼 = **선언**이다. 스텝은 전부 진입 시점에 확정되며, 시장을 다시 판정하는 동적 개입
  (조기청산·조기익절·상황 분류)은 존재하지 않는다. 실행기는 가격이 선언된 R 좌표에 닿았는지만 본다.
* 스텝 어휘 2개뿐: 도달 R에서 ①일부 청산(`PARTIAL_EXIT`) ②스톱 이동(`MOVE_STOP`, 이익 방향만 —
  no-retreat는 여기서도 불변식). 최종 TP/SL 좌표는 시나리오(도면) 소유 — 매뉴얼은 그 안에서의
  중간 규칙만 선언한다.
* 소유 = 프로덕션 08 계층. Replay Lab은 이 모듈을 **import만** 한다(관리자 이원화 금지 —
  R0-1 판정 D1'). 라이브 이식 시 같은 실행기가 08 동적 격자를 대체한다(백테스트 검증 후).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from enum import Enum
from typing import Tuple


class PlaybookAction(str, Enum):
    PARTIAL_EXIT = "partial_exit"
    MOVE_STOP = "move_stop"


@dataclass(frozen=True)
class PlaybookStep:
    """도달 R 좌표에서의 선언 액션 하나.

    ``trigger_r``: 진입 대비 이익 R(양수)이 이 값에 닿으면 발동. ``fraction``은 PARTIAL_EXIT
    전용(원 수량 대비 비율). ``stop_to_r``은 MOVE_STOP 전용 — 스톱을 "진입 대비 이 R 좌표"로
    이동(0.0 = 본절). 두 액션의 무관 필드는 0으로 고정한다(모호한 겸용 금지).
    """

    trigger_r: float
    action: PlaybookAction
    fraction: float = 0.0
    stop_to_r: float = 0.0

    def __post_init__(self) -> None:
        for name in ("trigger_r", "fraction", "stop_to_r"):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                raise ValueError(f"{name} must be a finite number")
        if self.trigger_r <= 0:
            raise ValueError("trigger_r must be positive (선언은 이익 좌표에서만)")
        if self.action is PlaybookAction.PARTIAL_EXIT:
            if not 0 < self.fraction < 1:
                raise ValueError("partial_exit fraction must be in (0, 1)")
            if self.stop_to_r != 0.0:
                raise ValueError("partial_exit step must not carry stop_to_r")
        else:  # MOVE_STOP
            if self.fraction != 0.0:
                raise ValueError("move_stop step must not carry fraction")
            if self.stop_to_r >= self.trigger_r:
                raise ValueError("stop_to_r must sit below its trigger (스톱이 트리거를 넘을 수 없음)")


@dataclass(frozen=True)
class ManagementPlaybook:
    """전략 1개에 딸린 사전 선언 관리 매뉴얼 — StrategyBundle의 3번째 요소.

    불변식(생성 시점 강제 — 실행기는 검증하지 않는다):
    * 스텝은 trigger_r 순 오름차순·중복 없음(같은 좌표에 두 선언 금지 — 모호성 제거).
    * PARTIAL_EXIT fraction 합 < 1 (전량은 시나리오의 최종 TP/SL 소유).
    * MOVE_STOP의 stop_to_r 단조 증가(no-retreat — 뒤 스텝이 스톱을 후퇴시킬 수 없음).
    """

    playbook_id: str
    steps: Tuple[PlaybookStep, ...] = ()

    def __post_init__(self) -> None:
        if not self.playbook_id.strip():
            raise ValueError("playbook_id must be non-empty")
        steps = tuple(self.steps)
        triggers = [s.trigger_r for s in steps]
        if triggers != sorted(triggers):
            raise ValueError("steps must be ascending by trigger_r")
        if len(set(triggers)) != len(triggers):
            raise ValueError("duplicate trigger_r (같은 좌표에 두 선언 금지)")
        total_fraction = sum(s.fraction for s in steps if s.action is PlaybookAction.PARTIAL_EXIT)
        if total_fraction >= 1:
            raise ValueError("partial_exit fractions must sum below 1 (잔량은 시나리오 종결 소유)")
        last_stop = -math.inf
        for step in steps:
            if step.action is PlaybookAction.MOVE_STOP:
                if step.stop_to_r <= last_stop:
                    raise ValueError("move_stop must be monotonic (no-retreat)")
                last_stop = step.stop_to_r
        object.__setattr__(self, "steps", steps)

    @property
    def digest(self) -> str:
        payload = json.dumps(
            {
                "playbook_id": self.playbook_id,
                "steps": [
                    {
                        "trigger_r": s.trigger_r,
                        "action": s.action.value,
                        "fraction": s.fraction,
                        "stop_to_r": s.stop_to_r,
                    }
                    for s in self.steps
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    @classmethod
    def hold_to_scenario(cls) -> "ManagementPlaybook":
        """스텝 0개 = 시나리오의 SL/TP가 전부인 가장 단순한 매뉴얼(기본값)."""
        return cls(playbook_id="hold_to_scenario_v1")


__all__ = ["ManagementPlaybook", "PlaybookAction", "PlaybookStep"]
