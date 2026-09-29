"""Ollama (`gemma4:12b`, the shared default model — `scripts/llm/ollama_client.py` — every consumer on this host
uses the one resident model) generative second pass (STRATEGY §19; PLAN I38-d): evidence quotes + reasoning + the
full `EventClassificationV1` body, JSON-Schema-constrained (`crypto_semantic.schema.ollama_json_schema`), timeout
and quote-match validated before the caller ever builds a VALID envelope. Only called from the idle-only path
(`classify.classify_event` after `idle_gate.read_idle().is_idle`); this module itself does not check idle — it is
a pure transport + validation client, like `scripts/llm/ollama_client.py` (kept separate rather than imported
across the `scripts/` ops boundary, ARCHITECTURE §4-1 Python one-shot layers).

**Shared-host contract** (must match every other consumer, `scripts/llm/ollama_client.py` comment,
2026-09-05 incident): ``num_ctx`` fixed at 20,480 (a differing value reloads the model for every consumer sharing
this Ollama instance) and ``think: false`` (a thinking model otherwise burns `num_predict` on hidden tokens and
returns an empty `response`).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from crypto_semantic import schema

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "gemma4:12b"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_RESPONSE_BYTES = 2_000_000
_SHARED_NUM_CTX = 20_480


class OllamaClassifyError(RuntimeError):
    """Transport failure, timeout, schema violation, or a quote not found verbatim in the source text."""


@dataclass(frozen=True)
class OllamaClassification:
    evidence_quotes: list[str]
    reasoning: str
    event_kind: str
    direction: str
    magnitude: int
    risk: str
    horizon: str
    affected: list[str]
    confidence: float
    policy_tone: str


def _check_loopback(base_url: str) -> str:
    import urllib.parse

    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK_HOSTS:
        raise OllamaClassifyError("Ollama endpoint must be loopback HTTP")
    return base_url.rstrip("/")


def build_prompt(text: str, instrument_ids: list[str]) -> str:
    ids = ", ".join(instrument_ids) if instrument_ids else "(none matched)"
    return (
        "You classify one crypto/macro news item for a trading research pipeline. "
        "Never invent facts not in the text. `evidence_quotes` must be exact substrings copied from the text "
        "below (verbatim, no paraphrase). `affected` must be a subset of the given instrument list "
        f"[{ids}] (empty list allowed). `confidence` is a plain decimal between 0 and 1 (e.g. 0.8) — never a "
        "1-5 or 1-10 scale. `policy_tone` must be exactly \"NOT_STATED\" unless `event_kind` is "
        "\"MACRO_STATEMENT\" (a central bank statement); do not set a tone for any other event kind.\n\n"
        f"TEXT:\n{text}\n"
    )


def classify(
    text: str,
    instrument_ids: list[str],
    *,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    timeout_s: float = 120.0,
) -> OllamaClassification:
    """Raises :class:`OllamaClassifyError` on timeout, transport failure, schema/enum violation, or an
    `evidence_quotes` entry that is not an exact substring of `text` (§19 검증)."""
    url = f"{_check_loopback(base_url)}/api/generate"
    body = json.dumps(
        {
            "model": model,
            "prompt": build_prompt(text, instrument_ids),
            "stream": False,
            "think": False,
            "format": schema.ollama_json_schema(instrument_ids),
            "options": {"temperature": 0.1, "num_ctx": _SHARED_NUM_CTX},
        }
    ).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise OllamaClassifyError(f"TIMEOUT_OR_TRANSPORT: {type(error).__name__}: {error}") from None
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise OllamaClassifyError("SCHEMA_INVALID: response exceeded 2 MB")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as error:
        raise OllamaClassifyError(f"SCHEMA_INVALID: outer response not JSON: {error}") from None
    response_text = document.get("response")
    if not isinstance(response_text, str) or not response_text.strip():
        raise OllamaClassifyError("SCHEMA_INVALID: empty response field")
    try:
        payload: dict[str, Any] = json.loads(response_text)
    except json.JSONDecodeError as error:
        raise OllamaClassifyError(f"SCHEMA_INVALID: response field not JSON: {error}") from None
    return validate_payload(payload, text, instrument_ids)


def validate_payload(payload: dict[str, Any], source_text: str, instrument_ids: list[str]) -> OllamaClassification:
    def fail(reason: str, detail: str) -> None:
        raise OllamaClassifyError(f"{reason}: {detail}")

    if payload.get("event_kind") not in schema.EVENT_KIND:
        fail("ENUM_INVALID", f"event_kind {payload.get('event_kind')!r}")
    if payload.get("direction") not in schema.DIRECTION:
        fail("ENUM_INVALID", f"direction {payload.get('direction')!r}")
    if payload.get("risk") not in schema.RISK:
        fail("ENUM_INVALID", f"risk {payload.get('risk')!r}")
    if payload.get("horizon") not in schema.HORIZON:
        fail("ENUM_INVALID", f"horizon {payload.get('horizon')!r}")
    if payload.get("policy_tone") not in schema.POLICY_TONE:
        fail("ENUM_INVALID", f"policy_tone {payload.get('policy_tone')!r}")
    magnitude = payload.get("magnitude")
    if not isinstance(magnitude, int) or not (0 <= magnitude <= schema.MAX_MAGNITUDE):
        fail("SCHEMA_INVALID", f"magnitude {magnitude!r}")
    quotes = payload.get("evidence_quotes")
    if not isinstance(quotes, list) or len(quotes) > schema.MAX_EVIDENCE_QUOTES or not all(isinstance(q, str) for q in quotes):
        fail("SCHEMA_INVALID", f"evidence_quotes {quotes!r}")
    for quote in quotes:
        if quote not in source_text:
            fail("QUOTE_MISMATCH", f"quote not found verbatim in source text: {quote!r}")
    # An impact claim needs at least one verbatim quote: this escalation pass exists to ground high-stakes readings
    # in the source text (§19 검증 "원문 인용 대조"); an empty list would pass the check above vacuously.
    if not quotes and (magnitude > 0 or payload["risk"] in ("HIGH", "CRITICAL")):
        fail("QUOTE_MISMATCH", "an impact claim (magnitude > 0 or HIGH/CRITICAL risk) carries no evidence quote")
    affected = payload.get("affected")
    if not isinstance(affected, list) or not all(isinstance(a, str) for a in affected):
        fail("SCHEMA_INVALID", f"affected {affected!r}")
    if not all(a in instrument_ids for a in affected):
        fail("SCHEMA_INVALID", f"affected {affected!r} outside instrument_ids {instrument_ids!r}")
    reasoning = payload.get("reasoning")
    if not isinstance(reasoning, str) or len(reasoning) > schema.MAX_REASONING_CHARS:
        fail("SCHEMA_INVALID", "reasoning missing or too long")
    confidence = payload.get("confidence")
    if not isinstance(confidence, (int, float)) or not (0.0 <= float(confidence) <= 1.0):
        fail("SCHEMA_INVALID", f"confidence {confidence!r}")
    policy_tone = payload["policy_tone"]
    if payload["event_kind"] != "MACRO_STATEMENT" and policy_tone != "NOT_STATED":
        fail("SCHEMA_INVALID", "policy_tone must be NOT_STATED outside MACRO_STATEMENT")
    return OllamaClassification(
        evidence_quotes=quotes,
        reasoning=reasoning,
        event_kind=payload["event_kind"],
        direction=payload["direction"],
        magnitude=magnitude,
        risk=payload["risk"],
        horizon=payload["horizon"],
        affected=affected,
        confidence=float(confidence),
        policy_tone=policy_tone,
    )


__all__ = ["OllamaClassification", "OllamaClassifyError", "build_prompt", "classify", "validate_payload"]
