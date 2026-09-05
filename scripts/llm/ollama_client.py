"""Single local-only Ollama client used by the Windows/macOS desk surfaces.

The trading project intentionally keeps LLM output advisory.  This module only
centralises transport, model discovery, timeouts, and response validation; it
does not grant an LLM any order, risk, or broker capability.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


DEFAULT_BASE_URL = "http://127.0.0.1:11434"
# 2026-09-05 실측 교체(control/ops/llm_bench 20260905-0556): gemma4:12b 94.6 vs qwen2.5:14b 71.4 —
# 코인 JSON 1.0·긴 원장 집계 1.0·VRAM 100% 적재·45 t/s. 이 PC 는 모델 1개만 적재되므로 전 소비자가
# 같은 모델을 쓴다(교체 시 5곳 일괄: stockbot local_llm · control ASK_MODEL · quant director · 쿠팡 선호).
DEFAULT_MODEL = "gemma4:12b"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_RESPONSE_BYTES = 2_000_000


class OllamaClientError(RuntimeError):
    """Raised when the local Ollama contract is unavailable or malformed."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def ollama_model() -> str:
    value = (os.environ.get("CRYPTO_OLLAMA_MODEL") or DEFAULT_MODEL).strip()
    if not value:
        raise OllamaClientError("CRYPTO_OLLAMA_MODEL must be non-empty")
    return value


def ollama_base_url() -> str:
    raw = (os.environ.get("CRYPTO_OLLAMA_BASE_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK_HOSTS:
        raise OllamaClientError(
            "Ollama endpoint must be loopback HTTP (127.0.0.1/localhost/::1); "
            "remote LLM endpoints are blocked to prevent trading-data exfiltration"
        )
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise OllamaClientError("Ollama endpoint must not contain credentials, query, or fragment")
    return raw


def _request_json(path: str, *, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    url = f"{ollama_base_url()}{path}"
    payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"} if payload is not None else {},
        method="POST" if payload is not None else "GET",
    )
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(raw) > _MAX_RESPONSE_BYTES:
                raise OllamaClientError("Ollama response exceeded 2 MB")
            document = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(512).decode("utf-8", errors="replace")
        raise OllamaClientError(f"Ollama HTTP {exc.code}: {detail or exc.reason}") from exc
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        raise OllamaClientError(f"Ollama connection failed: {type(exc).__name__}: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OllamaClientError(f"Ollama returned invalid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise OllamaClientError("Ollama response must be a JSON object")
    if document.get("error"):
        raise OllamaClientError(f"Ollama error: {document['error']}")
    return document


def ollama_status(*, timeout: float = 3.0) -> dict[str, Any]:
    """Return a secret-free health/model report suitable for the desktop UI."""

    model = ollama_model()
    try:
        document = _request_json("/api/tags", body=None, timeout=timeout)
        installed = sorted(
            str(row.get("name") or row.get("model") or "")
            for row in document.get("models", [])
            if isinstance(row, dict) and (row.get("name") or row.get("model"))
        )
        ready = model in installed
        return {
            "available": True,
            "ready": ready,
            "provider": "ollama-local",
            "model": model,
            "base_url": ollama_base_url(),
            "installed_models": installed,
            "reason": None if ready else f"configured model is not installed: {model}",
        }
    except OllamaClientError as exc:
        try:
            base_url = ollama_base_url()
        except OllamaClientError:
            base_url = "invalid-local-endpoint"
        return {
            "available": False,
            "ready": False,
            "provider": "ollama-local",
            "model": model,
            "base_url": base_url,
            "installed_models": [],
            "reason": str(exc),
        }


def generate_text(
    prompt: str,
    *,
    model: str | None = None,
    timeout: float = 180.0,
    temperature: float = 0.2,
    num_predict: int | None = None,
    json_mode: bool = False,
    schema: dict[str, Any] | None = None,
) -> str:
    chosen = (model or ollama_model()).strip()
    # num_ctx 는 이 PC 의 **공유 계약**(stockbot·관제·쿠팡 = 20,480). Ollama 는 num_ctx 가 다른 호출이 오면
    # 모델 서버를 통째로 재적재하므로, 생략(기본 4,096)하면 코인 호출 때마다 다른 소비자의 모델이 내려간다
    # (실측 2026-09-05: ollama ps CONTEXT 4096 "Stopping..." + 관제 질의 타임아웃).
    options: dict[str, Any] = {"temperature": float(temperature), "num_ctx": 20_480}
    if num_predict is not None:
        options["num_predict"] = int(num_predict)
    body: dict[str, Any] = {
        "model": chosen,
        "prompt": str(prompt),
        "stream": False,
        # 사고형 모델(gemma4·qwen3.5)은 think 를 끄지 않으면 사고 토큰이 num_predict 를 먹거나 답이
        # thinking 필드로 가고 response 가 빈다(실측 2026-09-05). 이 클라이언트는 최종 답만 쓴다.
        "think": False,
        "options": options,
    }
    if schema is not None:
        # Ollama structured outputs: ``format`` 에 JSON Schema 를 주면 서버가 문법 제약 디코딩으로
        # 그 키·타입만 내보낸다(0.5+). gemma4 가 자유 JSON 모드에서 analysis/summary_kr 같은 임의 키를
        # 덧붙여 소비자 검증(unknown keys)에서 브리핑이 통째로 실패하던 사고(2026-09-05)의 원천 차단.
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise ValueError("schema must be a JSON Schema object with type 'object'")
        body["format"] = schema
    elif json_mode:
        body["format"] = "json"
    document = _request_json("/api/generate", body=body, timeout=timeout)
    text = document.get("response")
    if not isinstance(text, str) or not text.strip():
        raise OllamaClientError("Ollama returned an empty response")
    return text.strip()


def generate_json(
    prompt: str,
    *,
    model: str | None = None,
    timeout: float = 180.0,
    temperature: float = 0.2,
    num_predict: int | None = None,
    schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw = generate_text(
        prompt,
        model=model,
        timeout=timeout,
        temperature=temperature,
        num_predict=num_predict,
        json_mode=True,
        schema=schema,
    )
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise OllamaClientError(f"Ollama JSON-mode payload was invalid: {exc}") from exc
    if not isinstance(document, dict):
        raise OllamaClientError("Ollama JSON-mode payload must be an object")
    return document


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "OllamaClientError",
    "generate_json",
    "generate_text",
    "ollama_base_url",
    "ollama_model",
    "ollama_status",
]
