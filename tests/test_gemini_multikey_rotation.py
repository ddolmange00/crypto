"""tests/test_gemini_multikey_rotation.py — 다중키 Gemini 쿼터 회전(429) 검증 (2026-06-07).

예비 키를 .env 에 추가하면 한 키 쿼터 소진(429) 시 다음 키로 회전 → 고빈도 진입을 Gemini 로
돌려도 쿼터 분산. 네트워크 모킹.
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock
from urllib.error import HTTPError

import engine.learn.ai_native.llm_client as lc


def _success_cm(text: str):
    cm = MagicMock()
    cm.__enter__.return_value.read.return_value = json.dumps({
        "candidates": [{"content": {"parts": [{"text": text}]}}]
    }).encode("utf-8")
    cm.__exit__.return_value = False
    return cm


def _reset(monkeypatch, **keys):
    for name in lc._GEMINI_KEY_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    for k, v in keys.items():
        monkeypatch.setenv(k, v)
    lc._gemini_key_exhausted.clear()


def test_key_pool_reads_all(monkeypatch):
    _reset(monkeypatch, GEMINI_API_KEY="k1", GEMINI_API_KEY_2="k2", GEMINI_API_KEY_3="k3")
    assert lc._gemini_api_keys() == ["k1", "k2", "k3"]
    assert lc.is_gemini_configured() is True
    assert lc._gemini_api_key() == "k1"  # backward-compat = 첫 키


def test_pool_dedup_and_empty(monkeypatch):
    _reset(monkeypatch, GEMINI_API_KEY="k1", GEMINI_API_KEY_2="k1", GEMINI_API_KEY_3="")
    assert lc._gemini_api_keys() == ["k1"]  # 중복·빈값 제외


def test_rotation_on_429_uses_next_key(monkeypatch):
    _reset(monkeypatch, GEMINI_API_KEY="k1", GEMINI_API_KEY_2="k2")
    state = {"n": 0}

    def fake_urlopen(req, timeout=None):
        state["n"] += 1
        if state["n"] == 1:   # 첫 키 → 429
            raise HTTPError("u", 429, "RESOURCE_EXHAUSTED", {}, None)
        return _success_cm('{"confidence":0.8}')   # 둘째 키 → 성공

    monkeypatch.setattr(lc, "urlopen", fake_urlopen)
    text, lat = lc._gemini_generate_json("gemini-2.5-flash-lite", "p", 5.0)
    assert text == '{"confidence":0.8}'      # 회전 성공
    assert state["n"] == 2                    # 두 키 시도
    assert lc._gemini_key_exhausted.get("k1", 0.0) > 0.0  # k1 cooldown 마킹


def test_all_keys_429_returns_none(monkeypatch):
    _reset(monkeypatch, GEMINI_API_KEY="k1", GEMINI_API_KEY_2="k2")
    monkeypatch.setattr(lc, "urlopen",
                        MagicMock(side_effect=HTTPError("u", 429, "quota", {}, None)))
    text, _ = lc._gemini_generate_json("m", "p", 5.0)
    assert text is None
    assert lc._gemini_key_exhausted.get("k1") and lc._gemini_key_exhausted.get("k2")


def test_exhausted_key_skipped_next_call(monkeypatch):
    _reset(monkeypatch, GEMINI_API_KEY="k1", GEMINI_API_KEY_2="k2")
    import time
    lc._gemini_key_exhausted["k1"] = time.monotonic() + 600  # k1 소진 상태
    assert lc._available_gemini_keys() == ["k2"]  # k1 건너뜀


def test_non_429_http_error_no_rotation(monkeypatch):
    _reset(monkeypatch, GEMINI_API_KEY="k1", GEMINI_API_KEY_2="k2")
    state = {"n": 0}

    def fake_urlopen(req, timeout=None):
        state["n"] += 1
        raise HTTPError("u", 500, "server error", {}, None)  # 500 → 회전 안 함

    monkeypatch.setattr(lc, "urlopen", fake_urlopen)
    text, _ = lc._gemini_generate_json("m", "p", 5.0)
    assert text is None
    assert state["n"] == 1                       # 회전 안 함(첫 키만)
    assert "k1" not in lc._gemini_key_exhausted  # 500 은 쿼터 아님 → 미마킹


def test_no_keys_returns_none(monkeypatch):
    _reset(monkeypatch)  # 키 없음
    text, lat = lc._gemini_generate_json("m", "p", 5.0)
    assert text is None and lat == 0.0
