"""tests/test_common_env.py — env 파서 commons SSOT (R1, 2026-06-13).

engine/infra/common/env.py 가 흡수한 cluster#0(AST-동일) 의미를 핀. 세 함수는 의미가 다르므로
(특히 "" 빈문자열 처리) 별개임을 고정 — 미래 변경이 발산 변종과 섞이지 않게.
"""
from __future__ import annotations

import pytest

from engine.infra.common.env import env_bool, env_flag, env_float


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("_CE_T", raising=False)
    yield


def test_env_bool_none_and_empty_return_default(monkeypatch):
    assert env_bool("_CE_T", True) is True            # 미설정 → default
    assert env_bool("_CE_T", False) is False
    monkeypatch.setenv("_CE_T", "")
    assert env_bool("_CE_T", True) is True             # "" → default (bool)


def test_env_bool_falsey_set(monkeypatch):
    for v in ("0", "false", "FALSE", "no", "off", " Off "):
        monkeypatch.setenv("_CE_T", v)
        assert env_bool("_CE_T", True) is False, v
    monkeypatch.setenv("_CE_T", "1")
    assert env_bool("_CE_T", False) is True


def test_env_flag_empty_is_false_not_default(monkeypatch):
    # flag 는 bool 과 달리 "" → False (set 에 "" 포함). default=True.
    assert env_flag("_CE_T") is True                   # 미설정(None) → default True
    monkeypatch.setenv("_CE_T", "")
    assert env_flag("_CE_T", True) is False            # "" → False (NOT default)
    monkeypatch.setenv("_CE_T", "0")
    assert env_flag("_CE_T") is False
    monkeypatch.setenv("_CE_T", "1")
    assert env_flag("_CE_T") is True


def test_env_float(monkeypatch):
    assert env_float("_CE_T", 1.5) == 1.5              # 미설정 → default
    monkeypatch.setenv("_CE_T", "")
    assert env_float("_CE_T", 1.5) == 1.5              # "" → default
    monkeypatch.setenv("_CE_T", "xx")
    assert env_float("_CE_T", 2.0) == 2.0              # 파싱실패 → default
    monkeypatch.setenv("_CE_T", "3.25")
    assert env_float("_CE_T", 1.0) == 3.25


def test_migrated_modules_alias_to_commons():
    # cluster#0 멤버가 commons 함수를 가리키는지(드리프트 방지 pin).
    from engine.execute.execution import position_adopter as pa
    from engine.observe.analysis import confluence as cf
    assert pa._env_bool is env_bool and pa._env_float is env_float
    assert cf._env_flag is env_flag
