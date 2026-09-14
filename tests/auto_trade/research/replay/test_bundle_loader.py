"""bundle.json 로더 (WEAPON_FORMAT §4) — 형태 매핑·거절·실물 검증 위임 계약."""
from __future__ import annotations

import json

import pytest

from auto_trade.position.playbook import PlaybookAction
from auto_trade.research.replay.bundle import (
    BundleDocumentError,
    bundle_from_document,
    load_bundle_file,
)
from auto_trade.strategies.spec import StrategyState


def _document() -> dict:
    return {
        "bundle_id": "A-tight-tp-v1",
        "strategy_id": "A_pullback_swing",
        "notes": "TP1 앞당김 실험",
        "parameter_overrides": {},
        "playbook": {
            "playbook_id": "partial-1r-be",
            "steps": [
                {"action": "partial_exit", "trigger_r": 1.0, "fraction": 0.3},
                {"action": "move_stop", "trigger_r": 1.5, "stop_to_r": 0.0},
            ],
        },
    }


def test_loads_the_format_document_end_to_end(tmp_path) -> None:
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(_document()), encoding="utf-8")
    bundle = load_bundle_file(path)
    assert bundle.bundle_id == "A-tight-tp-v1"
    assert bundle.strategy_id == "A_pullback_swing"
    assert bundle.playbook.playbook_id == "partial-1r-be"
    assert [step.action for step in bundle.playbook.steps] == [
        PlaybookAction.PARTIAL_EXIT,
        PlaybookAction.MOVE_STOP,
    ]
    assert bundle.playbook.steps[0].fraction == pytest.approx(0.3)


def test_action_case_is_tolerated_but_vocabulary_is_not() -> None:
    doc = _document()
    doc["playbook"]["steps"][0]["action"] = "PARTIAL_EXIT"  # 문서 관용 표기
    assert bundle_from_document(doc).playbook.steps[0].action is PlaybookAction.PARTIAL_EXIT
    doc["playbook"]["steps"][0]["action"] = "take_profit"  # 없는 어휘는 자리와 함께 거절
    with pytest.raises(BundleDocumentError, match=r"steps\[0\]\.action"):
        bundle_from_document(doc)


def test_falsy_parameter_overrides_are_rejected_not_degraded_to_none() -> None:
    """키 **부재**만 '오버라이드 없음'이다 — ``[]``/``0``/``""`` 는 오작성이지 빈 매핑이 아니다.

    종전 ``or {}`` 는 셋 다 조용히 '없음'으로 강등해, 대표님이 쓴 변주가 사라진 번들이 정상
    저장·실행됐다(성적표는 그 사실을 말하지 않는다).
    """
    for degraded in ([], 0, "", 0.0):
        doc = _document()
        doc["parameter_overrides"] = degraded
        with pytest.raises(BundleDocumentError, match="parameter_overrides must be an object"):
            bundle_from_document(doc)

    doc = _document()
    doc.pop("parameter_overrides")
    assert dict(bundle_from_document(doc).parameter_overrides) == {}
    doc = _document()
    doc["parameter_overrides"] = None
    assert dict(bundle_from_document(doc).parameter_overrides) == {}


def test_unknown_keys_are_rejected_loudly() -> None:
    doc = _document()
    doc["extra"] = 1
    with pytest.raises(BundleDocumentError, match="unknown bundle keys"):
        bundle_from_document(doc)
    doc = _document()
    doc["playbook"]["steps"][1]["percent"] = 50
    with pytest.raises(BundleDocumentError, match=r"steps\[1\] unknown keys"):
        bundle_from_document(doc)


def test_value_validation_stays_with_the_domain_objects() -> None:
    doc = _document()
    # no-retreat 위반(뒤 스텝이 스톱 후퇴)은 로더가 아니라 ManagementPlaybook 불변식이 잡는다
    doc["playbook"]["steps"] = [
        {"action": "move_stop", "trigger_r": 1.0, "stop_to_r": 0.5},
        {"action": "move_stop", "trigger_r": 2.0, "stop_to_r": 0.1},
    ]
    with pytest.raises(ValueError):
        bundle_from_document(doc)


def test_absent_playbook_means_pure_strategy_run() -> None:
    doc = _document()
    del doc["playbook"]
    bundle = bundle_from_document(doc)
    assert bundle.playbook.steps == ()


def test_force_state_is_parsed_from_the_document_and_defaults_to_absent() -> None:
    """로스터 가정축은 선언적이다 — 문서에 없으면 무기 선언 상태 그대로(라이브 로스터)."""
    doc = _document()
    doc["force_state"] = "active"
    assert bundle_from_document(doc).force_state is StrategyState.ACTIVE

    doc["force_state"] = "PASSIVE_OBSERVE"  # 문서 관용 표기(action 과 같은 규칙)
    assert bundle_from_document(doc).force_state is StrategyState.PASSIVE_OBSERVE

    doc = _document()
    assert bundle_from_document(doc).force_state is None
    doc["force_state"] = None
    assert bundle_from_document(doc).force_state is None


def test_an_unknown_force_state_is_refused_with_the_vocabulary() -> None:
    doc = _document()
    doc["force_state"] = "enabled"
    with pytest.raises(BundleDocumentError, match="force_state must be one of"):
        bundle_from_document(doc)


def test_a_force_state_bundle_file_loads_end_to_end(tmp_path) -> None:
    """런처(``scripts/replay/run_one.py``)가 부르는 파일 로더 경로 그대로."""
    doc = _document()
    doc["force_state"] = "active"
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert load_bundle_file(path).force_state is StrategyState.ACTIVE

