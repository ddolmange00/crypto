"""Classification decision policy (STRATEGY §19; PLAN I38-d): Ollaya first pass always runs (cheap, resident);
Ollama only runs when idle AND (high magnitude/risk OR low confidence on a relevant item) — the exact rule the
task and STRATEGY's 2026-09-27 note describe. Thresholds are `# unverified initial` (not yet promoted to
STRATEGY §12 PARAM-00 `llm.timeout_s` / `c_min`; this module names them locally until that promotion).

Decision (`classify_event`):
1. Ollaya reads relevance + event_kind/direction/magnitude/risk.
2. `relevance < RELEVANCE_MIN` -> magnitude forced to 0 (no catalyst on an off-topic story); still a VALID record
   (never FALLBACK for being off-topic, I13: a measured "no impact" is not the same as "could not classify").
3. Escalate to Ollama iff relevant AND (magnitude_bucket >= 2 OR risk in {HIGH, CRITICAL} OR confidence < C_MIN)
   AND `idle_gate.read_idle().is_idle` — else FALLBACK(NOT_CALLED) when escalation was warranted but the host is
   busy (deterministic, no silent skip of the FALLBACK record).
4. Ollama success -> VALID from its (evidence-quoted) output; Ollama failure -> FALLBACK with its own reason.
5. No escalation needed and confidence >= C_MIN -> VALID from Ollaya alone (empty evidence_quotes/reasoning —
   Ollaya never generates justification).
6. No escalation needed and confidence < C_MIN -> FALLBACK(LOW_CONFIDENCE).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from crypto_semantic import idle_gate, laya_classify, ollama_classify, outbox

#: `# unverified initial` (not yet in STRATEGY §12 PARAM-00; report as a promotion candidate).
C_MIN = 0.5
RELEVANCE_MIN = 0.2
HIGH_RISK = ("HIGH", "CRITICAL")
PROMPT_VERSION = "crypto_semantic.v1"


@dataclass(frozen=True)
class ClassifyOutcome:
    instrument_ids: list[str]
    envelope: dict[str, Any]
    escalated: bool
    laya: laya_classify.LayaResult | None  # None = Ollaya itself failed (FALLBACK row)


def now_us() -> int:
    return int(dt.datetime.now(dt.timezone.utc).timestamp() * 1_000_000)


def _laya_valid_envelope(
    laya: laya_classify.LayaResult,
    instrument_ids: list[str],
    input_hash: str,
    generated_at_us: int,
    *,
    magnitude: int,
    relevant: bool,
) -> dict[str, Any]:
    """`relevant=False` forces `direction`/`risk` to their UNKNOWN readings too (not just `magnitude=0`): a
    story judged off-topic should not carry an on-topic risk/direction reading from the same laya call (an
    internally consistent "no catalyst" record, never a laundered mix of "no impact" + "CRITICAL risk")."""
    classification = {
        "evidence_quotes": [],
        "reasoning": "",
        "event_kind": laya.event_kind.choice,
        "direction": laya.direction.choice if relevant else "UNCLEAR",
        "magnitude": magnitude,
        "risk": laya.risk.choice if relevant else "UNKNOWN",
        "horizon": "UNKNOWN",
        "affected": instrument_ids,
        "confidence": laya.overall_confidence,
        "policy_tone": "NOT_STATED",
    }
    return outbox.build_valid_envelope(
        classification=classification,
        model=laya_classify.client.DEFAULT_MODEL,
        prompt_version=PROMPT_VERSION,
        input_hash=input_hash,
        generated_at_us=generated_at_us,
    )


def classify_event(
    text: str,
    instrument_ids: list[str],
    *,
    source_id: str,
    event_id: str,
    ollaya_base_url: str = laya_classify.client.DEFAULT_BASE_URL,
    ollama_base_url: str = ollama_classify.DEFAULT_BASE_URL,
    force_idle: bool | None = None,
) -> ClassifyOutcome:
    """`force_idle` overrides the live idle read (tests only; `None` = read the real host state)."""
    input_hash = outbox.compute_input_hash(source_id, event_id, text)
    generated_at_us = now_us()
    try:
        laya = laya_classify.classify(text, base_url=ollaya_base_url)
    except laya_classify.LayaClassifyError as error:
        family = str(error).split(":", 1)[0]
        reason = {"TIMEOUT_OR_TRANSPORT": "TIMEOUT", "ENUM_INVALID": "ENUM_INVALID"}.get(family, "SCHEMA_INVALID")
        envelope = outbox.build_fallback_envelope(
            reason=reason, model=laya_classify.client.DEFAULT_MODEL,
            prompt_version=PROMPT_VERSION, input_hash=input_hash, generated_at_us=now_us(),
        )
        return ClassifyOutcome(instrument_ids, envelope, escalated=False, laya=None)
    relevant = laya.relevance >= RELEVANCE_MIN
    magnitude_bucket = laya.magnitude_bucket if relevant else 0
    high_stakes = magnitude_bucket >= 2 or laya.risk.choice in HIGH_RISK
    low_confidence = laya.overall_confidence < C_MIN
    needs_escalation = relevant and (high_stakes or low_confidence)

    if needs_escalation:
        idle = force_idle if force_idle is not None else idle_gate.read_idle().is_idle
        if not idle:
            envelope = outbox.build_fallback_envelope(
                reason="NOT_CALLED", model=ollama_classify.DEFAULT_MODEL,
                prompt_version=PROMPT_VERSION, input_hash=input_hash, generated_at_us=generated_at_us,
            )
            return ClassifyOutcome(instrument_ids, envelope, escalated=False, laya=laya)
        try:
            result = ollama_classify.classify(text, instrument_ids, base_url=ollama_base_url)
        except ollama_classify.OllamaClassifyError as error:
            reason = str(error).split(":", 1)[0]
            if reason not in (
                "TIMEOUT_OR_TRANSPORT", "SCHEMA_INVALID", "ENUM_INVALID", "QUOTE_MISMATCH",
            ):
                reason = "SCHEMA_INVALID"
            fallback_reason = "TIMEOUT" if reason == "TIMEOUT_OR_TRANSPORT" else reason
            envelope = outbox.build_fallback_envelope(
                reason=fallback_reason, model=ollama_classify.DEFAULT_MODEL,
                prompt_version=PROMPT_VERSION, input_hash=input_hash, generated_at_us=now_us(),
            )
            return ClassifyOutcome(instrument_ids, envelope, escalated=True, laya=laya)
        if result.confidence < C_MIN:
            envelope = outbox.build_fallback_envelope(
                reason="LOW_CONFIDENCE", model=ollama_classify.DEFAULT_MODEL,
                prompt_version=PROMPT_VERSION, input_hash=input_hash, generated_at_us=now_us(),
            )
            return ClassifyOutcome(instrument_ids, envelope, escalated=True, laya=laya)
        classification = {
            "evidence_quotes": result.evidence_quotes,
            "reasoning": result.reasoning,
            "event_kind": result.event_kind,
            "direction": result.direction,
            "magnitude": result.magnitude,
            "risk": result.risk,
            "horizon": result.horizon,
            "affected": result.affected,
            "confidence": result.confidence,
            "policy_tone": result.policy_tone,
        }
        envelope = outbox.build_valid_envelope(
            classification=classification, model=ollama_classify.DEFAULT_MODEL,
            prompt_version=PROMPT_VERSION, input_hash=input_hash, generated_at_us=now_us(),
        )
        return ClassifyOutcome(instrument_ids, envelope, escalated=True, laya=laya)

    if not relevant:
        envelope = _laya_valid_envelope(
            laya, instrument_ids, input_hash, generated_at_us, magnitude=0, relevant=False
        )
        return ClassifyOutcome(instrument_ids, envelope, escalated=False, laya=laya)
    # `needs_escalation` was False and `relevant` is True here, so `low_confidence` is necessarily False too
    # (`needs_escalation = relevant and (high_stakes or low_confidence)`) — the only remaining case is a
    # confident, low-stakes reading straight from Ollaya.
    assert not low_confidence and not high_stakes  # noqa: S101 (documents the control-flow invariant above)
    envelope = _laya_valid_envelope(
        laya, instrument_ids, input_hash, generated_at_us, magnitude=magnitude_bucket, relevant=True
    )
    return ClassifyOutcome(instrument_ids, envelope, escalated=False, laya=laya)


__all__ = ["C_MIN", "RELEVANCE_MIN", "ClassifyOutcome", "classify_event", "now_us"]
