"""context_builder._scalar / _yaml_block YAML-escape 정합성 테스트 (P3 감사 수정).

버그: _scalar 가 double-quote 래핑 시 임베드 '"'/'\\' 를 escape 안 해 malformed YAML 생성
→ LLM 프롬프트 깨짐. 수정 후: 표준 YAML double-quoted escape 적용. 전략 무관(순수 직렬화).
"""
from __future__ import annotations

import yaml

from engine.learn.ai_native.context_builder import _scalar, _yaml_block


def _roundtrip(value):
    """단일 값을 YAML scalar 로 직렬화 → 파싱 → 원값 복원되는지."""
    return yaml.safe_load(_scalar(value))


def test_plain_values_unchanged():
    # 특수문자 없는 값은 래핑/escape 없이 그대로 (회귀: 기존 동작 보존)
    assert _scalar("mean_revert") == "mean_revert"
    assert _scalar(None) == "null"
    assert _scalar(True) == "true"
    assert _scalar(False) == "false"
    assert _scalar(3) == "3"
    assert _scalar(1.5) == "1.5"


def test_empty_string_roundtrips_not_null():
    # 빈 문자열은 YAML null 이 아니라 "" 로 보존(⑤-S2: scenario_type="" = MR 포지션, LLM 입력 정합)
    assert _scalar("") == '""'
    assert _roundtrip("") == ""


def test_embedded_quote_is_escaped_and_roundtrips():
    v = 'strategy: "mean_revert"'
    out = _scalar(v)
    # 더이상 raw 임베드 quote 가 닫는 quote 로 오인되지 않음
    assert out.startswith('"') and out.endswith('"')
    assert _roundtrip(v) == v


def test_embedded_backslash_roundtrips():
    v = "path C:\\\\x\\y"
    assert _roundtrip(v) == v


def test_quote_and_backslash_together_roundtrip():
    v = 'a"b\\c'
    assert _roundtrip(v) == v


def test_control_chars_roundtrip():
    assert _roundtrip("line1\nline2") == "line1\nline2"
    assert _roundtrip("a\tb") == "a\tb"
    assert _roundtrip("a\r\nb") == "a\r\nb"


def test_colon_and_hash_roundtrip():
    assert _roundtrip("k: v") == "k: v"
    assert _roundtrip("v # comment") == "v # comment"


def test_yaml_block_with_adversarial_dict_is_valid_yaml():
    # 자유서술 필드에 quote/backslash/콜론/개행이 섞여도 블록 전체가 valid YAML 이어야 함
    d = {
        "reasoning": 'price broke "support": sharp\\drop\nmomentum down',
        "regime": "risk: off # caution",
        "score": 42,
        "side": "short",
    }
    block = _yaml_block(d)
    parsed = yaml.safe_load(block)
    assert parsed["reasoning"] == 'price broke "support": sharp\\drop\nmomentum down'
    assert parsed["regime"] == "risk: off # caution"
    assert parsed["score"] == 42
    assert parsed["side"] == "short"


def test_yaml_block_list_with_special_chars_valid():
    block = _yaml_block(['a"b', "c:d", "e\\f", "plain"])
    parsed = yaml.safe_load(block)
    assert parsed == ['a"b', "c:d", "e\\f", "plain"]
