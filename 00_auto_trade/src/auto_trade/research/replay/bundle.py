"""StrategyBundle — 백테스터의 실행 단위 (대표님 확정: 전략·시나리오·관리매뉴얼 한 세트).

> "전략-시나리오-매매 이 세가지가 한묶음으로 세트로 들어가는 백테스팅 프로그램이야.
> 앞으로 전략은 이 세가지 안에서만 돌아가." (11_replay/Goal.md §0)

묶음의 3요소와 소유:
* 전략+시나리오 = 기존 `WeaponManifest`가 이미 콜로케이션(spec+detectors+blueprint) —
  여기서 재선언하지 않고 `strategy_id`로 참조한다(이원화 금지).
* 관리매뉴얼 = `manage/playbook.ManagementPlaybook`(프로덕션 08 소유) 실물 포함.
* `force_state` = 이 번들이 그 무기의 로스터 상태(`StrategyState`)를 **이 런에서만** 덮어쓰는
  선언(기본 None = 무기 선언 그대로 = 라이브 로스터). PASSIVE_OBSERVE 무기는 04 에서
  `REJECT:passive_observe` 로 멈추므로 시나리오 0 = 성적표가 없는데, 그 무기를 "돈을 걸었다면"
  채점하는 것이 Replay Lab 의 존재 이유다. 적용의 소유는 조립
  (`app/composition._apply_forced_state`)이고, 성적표는 이 축이 걸린 런을 `bundle.force_state`
  와 `bundle.effect` 두 자리에 표시한다(가정 성적표가 라이브 로스터 성적으로 읽히지 않게).
* `parameter_overrides` = 이 번들이 무기 기본 파라미터에 얹는 선언적 수치(백테스트 변주축).
  검증의 소유는 셋으로 나뉜다(여기서는 형태 = 유한 수치만 본다):
  ① **조립**(`app/composition._apply_parameter_overrides`) = 키가 그 무기 SPEC 에 선언돼
     있는지 · 유한 수치인지 · 생성자 바인딩 다이얼이 아닌지. **범위는 보지 않는다.**
  ② **런타임 접근자**(`strategy/primitives.parameter` — detector 별 lower/upper·정수 요구)가
     값의 도메인을 판정하고, 밖이면 `DetectorConfigurationError` 를 낸다.
  ③ 그 오류는 셀 사유로 강등돼 런을 끝까지 돌게 두므로, 리플레이 드라이버가 런 종료 시 그
     사유를 읽어 **성적표를 쓰지 않고** 크게 실패한다(`replay/driver.ReplayMisconfigured`).
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from auto_trade.position.playbook import ManagementPlaybook, PlaybookAction, PlaybookStep
from auto_trade.strategies.spec import StrategyState


@dataclass(frozen=True)
class StrategyBundle:
    bundle_id: str
    strategy_id: str
    playbook: ManagementPlaybook
    parameter_overrides: Mapping[str, float] = field(default_factory=dict)
    #: 이 런에서만 무기의 로스터 상태를 덮어쓰는 선언 (None = 무기 선언 그대로 = 라이브 로스터).
    #: 조립이 이 값을 SPEC 에 얹으므로(``app/composition._apply_forced_state``) 04
    #: ``may_materialize`` 가 그 하나의 spec 을 통해 바뀐다 — 우회 분기 없음.
    force_state: StrategyState | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        for name in ("bundle_id", "strategy_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be non-empty")
        if self.force_state is not None and not isinstance(self.force_state, StrategyState):
            raise ValueError("force_state must be a StrategyState or None")
        overrides = {}
        for key, value in dict(self.parameter_overrides).items():
            if not key.strip():
                raise ValueError("override key must be non-empty")
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                raise ValueError(f"override {key} must be a finite number")
            overrides[key] = float(value)
        object.__setattr__(self, "parameter_overrides", MappingProxyType(overrides))

    def _digest_payload(self, *, labelled: bool) -> str:
        payload = {
            "strategy_id": self.strategy_id,
            "playbook": self.playbook.digest,
            "parameter_overrides": dict(self.parameter_overrides),
            # 강제 상태는 그 런이 **무엇을 채점했는지**를 바꾼다(관측 전용 무기가 진입한다)
            # — identity 에 넣지 않으면 강제 런과 로스터 런이 같은 run_id 아래 같은 store 를
            # 다툰다. None = "" 로 실어 축 없는 번들도 한 가지 표현만 갖는다.
            "force_state": "" if self.force_state is None else self.force_state.value,
        }
        if labelled:
            payload["bundle_id"] = self.bundle_id
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))

    @property
    def digest(self) -> str:
        """번들 identity — 재현성 계약의 입력 축(동일 digest = 동일 백테스트 거동).

        ``bundle_id`` 를 **포함**한다: 이 축은 런 저장소를 가르는 라벨이므로, 같은 거동을 두
        이름으로 돌린 두 런이 같은 run_id 아래 같은 store 를 다투면 안 된다.
        """
        return hashlib.sha256(self._digest_payload(labelled=True).encode()).hexdigest()

    @property
    def behavior_digest(self) -> str:
        """**거동** 축만의 digest — 라벨(``bundle_id``)·메모를 뺀 전략·매뉴얼·오버라이드·강제 상태.

        왜 두 개인가(2026-09-09 검수 S2): "두 팔이 다른 것을 재는가"는 라벨의 질문이 아니다.
        ``digest`` 하나로 A/B 동일성을 판정하면 내용이 같고 이름만 다른 두 번들이 정당한 대조로
        통과해 Δℓ≡0 성적표가 "차이 없음"이라는 **측정 결과**로 읽힌다(실제로는 같은 것을 두 번
        잰 것). 러너의 동일성 거절과 계보 trial 키는 이 축을 쓰고, 런 저장소를 가르는 identity 는
        위 ``digest`` 가 그대로 진다.
        """
        return hashlib.sha256(self._digest_payload(labelled=False).encode()).hexdigest()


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
        "bundle_id", "strategy_id", "notes", "parameter_overrides", "playbook", "force_state",
    }
    if unknown:
        raise BundleDocumentError(f"unknown bundle keys: {sorted(unknown)}")
    playbook_doc = document.get("playbook")
    if playbook_doc is None:
        # 매뉴얼을 선언하지 않은 번들 = 배치와 **같은 기준 매뉴얼**로 채점된다(identity 통일, §3-K):
        # 예전의 즉석 ``playbook_id="none"`` 은 내용이 같은데(스텝 0) 이름만 달라 성적표·변천사
        # 원장에 두 identity 를 만들었다. 생성자는 08 이 소유한 ``hold_to_scenario()`` 하나이고
        # (``replay.batch.BASELINE_SCORING_PLAYBOOK`` 도 그 인스턴스다 — batch 를 import 하면
        # batch→bundle 순환이라 같은 생성자를 직접 부른다), 셋이 하나의 digest 를 공유한다.
        playbook = ManagementPlaybook.hold_to_scenario()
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
    # 키 부재만 "오버라이드 없음"이다 — ``or {}`` 는 ``[]``/``0``/``""`` 같은 falsy 오작성을
    # 조용히 '없음'으로 강등해 의도와 다른 번들을 만든다(잘못은 잘못으로 보이게).
    overrides = document.get("parameter_overrides")
    if overrides is None:
        overrides = {}
    elif not isinstance(overrides, Mapping):
        raise BundleDocumentError(
            f"parameter_overrides must be an object: {type(overrides).__name__}"
        )
    # 키 부재/null = 축 없음(무기 선언 상태 그대로). 그 밖은 어휘 전량을 인용하며 거절한다 —
    # 오타난 상태가 조용히 '없음'이 되면 대표님이 켠 축이 사라진 런이 정상 실행된다.
    raw_state = document.get("force_state")
    if raw_state is None:
        force_state = None
    else:
        try:
            force_state = StrategyState(str(raw_state).strip().lower())
        except ValueError as exc:
            raise BundleDocumentError(
                "force_state must be one of "
                f"{[item.value for item in StrategyState]}: {raw_state!r}"
            ) from exc
    return StrategyBundle(
        bundle_id=str(document.get("bundle_id", "")),
        strategy_id=str(document.get("strategy_id", "")),
        playbook=playbook,
        parameter_overrides=dict(overrides),
        force_state=force_state,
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
