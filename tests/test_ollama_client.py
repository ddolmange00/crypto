from __future__ import annotations

import json

import pytest

from scripts.llm import ollama_client as client


class _Response:
    def __init__(self, document):
        self._body = json.dumps(document).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        return self._body if size < 0 else self._body[:size]


class _Opener:
    def __init__(self, documents):
        self.documents = iter(documents)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        return _Response(next(self.documents))


def test_remote_ollama_endpoint_is_blocked(monkeypatch):
    monkeypatch.setenv("CRYPTO_OLLAMA_BASE_URL", "https://example.com/ollama")
    with pytest.raises(client.OllamaClientError, match="loopback"):
        client.ollama_base_url()


def test_status_reports_configured_model(monkeypatch):
    opener = _Opener([{"models": [{"name": "gemma4:12b"}, {"name": "qwen3.5:9b"}]}])
    monkeypatch.setattr(client.urllib.request, "build_opener", lambda *_args: opener)
    monkeypatch.delenv("CRYPTO_OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("CRYPTO_OLLAMA_MODEL", raising=False)

    status = client.ollama_status()

    assert status["ready"] is True
    assert status["model"] == client.DEFAULT_MODEL == "gemma4:12b"
    assert status["base_url"] == "http://127.0.0.1:11434"
    assert opener.requests[0][0].full_url.endswith("/api/tags")


def test_generate_json_validates_nested_payload(monkeypatch):
    opener = _Opener([{"response": '{"market_thesis":"관망"}'}])
    monkeypatch.setattr(client.urllib.request, "build_opener", lambda *_args: opener)

    result = client.generate_json("facts", timeout=7.0)

    assert result == {"market_thesis": "관망"}
    request, timeout = opener.requests[0]
    sent = json.loads(request.data.decode("utf-8"))
    assert sent["model"] == client.DEFAULT_MODEL == "gemma4:12b"
    assert sent["format"] == "json"
    # 사고형 모델은 think 를 끄지 않으면 JSON 이 thinking 필드로 가고 response 가 빈다(실측 2026-09-05)
    assert sent["think"] is False
    assert timeout == 7.0


def test_oversized_response_is_rejected(monkeypatch):
    class _LargeResponse(_Response):
        def read(self, size=-1):
            return b"x" * (client._MAX_RESPONSE_BYTES + 1)

    class _LargeOpener:
        def open(self, request, timeout):
            return _LargeResponse({})

    monkeypatch.setattr(client.urllib.request, "build_opener", lambda *_args: _LargeOpener())
    with pytest.raises(client.OllamaClientError, match="exceeded"):
        client.generate_text("facts")
