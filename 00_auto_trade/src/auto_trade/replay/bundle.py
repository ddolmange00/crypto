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
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from auto_trade.manage.playbook import ManagementPlaybook, PlaybookAction, PlaybookStep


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


class BundleDocumentError(ValueError):
    """bundle.json 이 스키마(WEAPON_FORMAT §4)와 어긋난다 — 어긋난 자리를 그대로 말한다."""


def bundle_from_document(document: Mapping[str, object]) -> StrategyBundle:
    """WEAPON_FORMAT §4 스키마의 JSON 문서 → StrategyBundle.

    필드 검증의 소유는 각 실물이다(StrategyBundle/ManagementPlaybook/PlaybookStep 의
    ``__post_init__`` — 오름차순·fraction 합·no-retreat·유한 숫자). 이 함수는 **형태 매핑**만
    한다: 없는 키·모르는 키·잘못된 타입을 어긋난 자리와 함께 크게 거절한다(조용한 기본값 금지).
    """
    if not isinstance(document, Mapping):
        raise BundleDocumentError("bundle document must be a JSON object")
    unknown = set(document) - {
        "bundle_id", "strategy_id", "notes", "parameter_overrides", "playbook",
    }
    if unknown:
        raise BundleDocumentError(f"unknown bundle keys: {sorted(unknown)}")
    playbook_doc = document.get("playbook")
    if playbook_doc is None:
        playbook = ManagementPlaybook(playbook_id="none", steps=())
    elif isinstance(playbook_doc, Mapping):
        unknown_pb = set(playbook_doc) - {"playbook_id", "steps"}
        if unknown_pb:
            raise BundleDocumentError(f"unknown playbook keys: {sorted(unknown_pb)}")
        steps = []
        raw_steps = playbook_doc.get("steps") or ()
        if not isinstance(raw_steps, (list, tuple)):
            raise BundleDocumentError("playbook.steps must be an array")
        for index, raw in enumerate(raw_steps):
            if not isinstance(raw, Mapping):
                raise BundleDocumentError(f"playbook.steps[{index}] must be an object")
            unknown_step = set(raw) - {"action", "trigger_r", "fraction", "stop_to_r"}
            if unknown_step:
                raise BundleDocumentError(
                    f"playbook.steps[{index}] unknown keys: {sorted(unknown_step)}"
                )
            try:
                action = PlaybookAction(str(raw.get("action", "")).strip().lower())
            except ValueError as exc:
                raise BundleDocumentError(
                    f"playbook.steps[{index}].action must be one of "
                    f"{[item.value for item in PlaybookAction]}: {raw.get('action')!r}"
                ) from exc
            # 수치 필드 타입 게이트 (grok T5 S2, 2026-08-04 — overrides 의 bool 거절과 동일
            # 계약): ``float(True)==1.0``/``float("1.5")`` 로 bool·문자열이 수치로 둔갑하던
            # 강제변환을 닫는다. 키 **생략**은 포맷의 정당한 표현이다 — action 별 배타 검증
            # (PlaybookStep: partial_exit 은 stop_to_r 금지, move_stop 은 fraction 금지)이
            # 0.0 sentinel 을 소유하므로 여기서 필수화하지 않는다.
            def _step_number(key: str) -> float:
                if key not in raw:
                    return 0.0  # 생략 = "해당 없음" (PlaybookStep 배타 검증이 소유)
                value = raw[key]
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise BundleDocumentError(
                        f"playbook.steps[{index}].{key} must be a number: {value!r}"
                    )
                return float(value)

            steps.append(
                PlaybookStep(
                    trigger_r=_step_number("trigger_r"),
                    action=action,
                    fraction=_step_number("fraction"),
                    stop_to_r=_step_number("stop_to_r"),
                )
            )
        playbook = ManagementPlaybook(
            playbook_id=str(playbook_doc.get("playbook_id", "")),
            steps=tuple(steps),
        )
    else:
        raise BundleDocumentError("playbook must be an object or absent")
    overrides = document.get("parameter_overrides") or {}
    if not isinstance(overrides, Mapping):
        raise BundleDocumentError("parameter_overrides must be an object")
    return StrategyBundle(
        bundle_id=str(document.get("bundle_id", "")),
        strategy_id=str(document.get("strategy_id", "")),
        playbook=playbook,
        parameter_overrides=dict(overrides),
        notes=str(document.get("notes", "")),
    )


def load_bundle_file(path: "str | Path") -> StrategyBundle:
    """bundle.json 파일 → StrategyBundle (Replay Lab '폴더 추가→인식' 의 로더)."""
    raw = Path(path).read_text(encoding="utf-8")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BundleDocumentError(f"{path} is not valid JSON: {exc}") from exc
    return bundle_from_document(document)


__all__ = [
    "BundleDocumentError",
    "StrategyBundle",
    "bundle_from_document",
    "load_bundle_file",
]
