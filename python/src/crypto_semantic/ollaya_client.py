"""Ollaya resident classifier client (STRATEGY §19 · §19 2026-09-27 note: 상주는 분류기만; ARCHITECTURE §4-1).
Loopback-only ``POST /api/decide`` (verified live 2026-09-28: `choice` → `choice`/`confidence`/`probabilities`,
`score` → `score`/`confidence`/`legend`/`probabilities` (a continuous value, not necessarily integral — the caller
buckets it), `noul` → `noul` probability only). No market/position data ever enters `state` (the LLM never sees a
position, STRATEGY §19 입력).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Literal

DEFAULT_BASE_URL = "http://127.0.0.1:11435"
DEFAULT_MODEL = "laya:multilingual"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_RESPONSE_BYTES = 2_000_000

QuestionType = Literal["choice", "score", "noul"]


class OllayaClientError(RuntimeError):
    """Ollaya unavailable, malformed response, or a disallowed (non-loopback) endpoint."""


def ollaya_base_url(base_url: str = DEFAULT_BASE_URL) -> str:
    import urllib.parse

    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK_HOSTS:
        raise OllayaClientError("Ollaya endpoint must be loopback HTTP (127.0.0.1/localhost/::1)")
    return base_url.rstrip("/")


def decide(
    state: str,
    questions: dict[str, dict[str, Any]],
    *,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    keep_alive: str = "5m",
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    """``POST /api/decide``; returns the parsed ``answers`` dict keyed by question id. ``state`` never carries
    price/position/account data (§19 입력 — text-event fields only)."""
    url = f"{ollaya_base_url(base_url)}/api/decide"
    body = json.dumps(
        {"model": model, "state": state, "questions": questions, "keep_alive": keep_alive}
    ).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        detail = error.read(500).decode("utf-8", "replace")
        raise OllayaClientError(f"Ollaya HTTP {error.code}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise OllayaClientError(f"Ollaya connection failed: {type(error).__name__}: {error}") from None
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise OllayaClientError("Ollaya response exceeded 2 MB")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as error:
        raise OllayaClientError(f"Ollaya returned invalid JSON: {error}") from None
    if "error" in document:
        raise OllayaClientError(f"Ollaya error: {document['error']}")
    answers = document.get("answers")
    if not isinstance(answers, dict):
        raise OllayaClientError("Ollaya response missing 'answers'")
    return answers


def choice_question(instructions: str, criteria: list[str]) -> dict[str, Any]:
    return {"type": "choice", "instructions": instructions, "criteria": criteria}


def score_question(instructions: str, legend: list[str]) -> dict[str, Any]:
    return {"type": "score", "instructions": instructions, "criteria": legend}


def noul_question(instructions: str) -> dict[str, Any]:
    return {"type": "noul", "instructions": instructions}


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "OllayaClientError",
    "choice_question",
    "decide",
    "noul_question",
    "ollaya_base_url",
    "score_question",
]
