"""StrategyBundle — 백테스터의 실행 단위 (대표님 확정: 전략·시나리오·관리매뉴얼 한 세트).

> "전략-시나리오-매매 이 세가지가 한묶음으로 세트로 들어가는 백테스팅 프로그램이야.
> 앞으로 전략은 이 세가지 안에서만 돌아가." (11_replay/Goal.md §0)

묶음의 3요소와 소유:
* 전략+시나리오 = 기존 `WeaponManifest`가 이미 콜로케이션(spec+detectors+blueprint) —
  여기서 재선언하지 않고 `strategy_id`로 참조한다(이원화 금지).
* 관리매뉴얼 = `manage/playbook.ManagementPlaybook`(프로덕션 08 소유) 실물 포함.
* `parameter_overrides` = 이 번들이 무기 기본 파라미터에 얹는 선언적 수치(백테스트 변주축).
  키 존재·범위 검증은 조립 시점에 무기 spec이 수행한다(여기서는 형태만).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from auto_trade.manage.playbook import ManagementPlaybook


@dataclass(frozen=True)
class StrategyBundle:
    bundle_id: str
    strategy_id: str
    playbook: ManagementPlaybook
    parameter_overrides: Mapping[str, float] = field(default_factory=dict)
    notes: str = ""

    def __post_init__(self) -> None:
        for name in ("bundle_id", "strategy_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be non-empty")
        overrides = {}
        for key, value in dict(self.parameter_overrides).items():
            if not key.strip():
                raise ValueError("override key must be non-empty")
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                raise ValueError(f"override {key} must be a finite number")
            overrides[key] = float(value)
        object.__setattr__(self, "parameter_overrides", MappingProxyType(overrides))

    @property
    def digest(self) -> str:
        """번들 identity — 재현성 계약의 입력 축(동일 digest = 동일 백테스트 거동)."""
        payload = json.dumps(
            {
                "bundle_id": self.bundle_id,
                "strategy_id": self.strategy_id,
                "playbook": self.playbook.digest,
                "parameter_overrides": dict(self.parameter_overrides),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()


__all__ = ["StrategyBundle"]
