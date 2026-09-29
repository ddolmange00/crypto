"""Ollaya (`laya:multilingual`) first pass: §19 enum questions + a relevance probability (STRATEGY §19; PLAN
I38-d). Resident, cheap (~0.7GB, tens of ms, verified live 2026-09-28), never generates evidence quotes or
reasoning — those are Ollama's job (`ollama_classify`) when escalation fires. A relevant-but-low-confidence or
high-stakes reading is a *candidate* for escalation, decided by `classify.classify_event`, not by this module.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from crypto_semantic import ollaya_client as client
from crypto_semantic import schema

RELEVANCE_INSTRUCTIONS = (
    "Is this headline/summary about crypto markets, a crypto company or protocol, or a macro event "
    "(central bank, inflation data, regulation) that would move crypto prices?"
)
EVENT_KIND_INSTRUCTIONS = "Classify the type of crypto/macro news event."
DIRECTION_INSTRUCTIONS = (
    "Is this positive or negative for risk assets in general and for the mentioned coin specifically?"
)
MAGNITUDE_INSTRUCTIONS = "How large is the likely market impact?"
MAGNITUDE_LEGEND = ["0 no catalyst", "1 minor", "2 moderate", "3 major"]
RISK_INSTRUCTIONS = "Immediate risk level to a holder of the mentioned coin (CRITICAL = exchange halt/hack/depeg-scale)."


class LayaClassifyError(RuntimeError):
    """Prefix = §19 fallback family, mirroring `ollama_classify.OllamaClassifyError`: ``TIMEOUT_OR_TRANSPORT:``
    (Ollaya down/unreachable), ``SCHEMA_INVALID:`` (malformed answers), ``ENUM_INVALID:`` (a choice outside its §19
    enum). The caller writes the one deterministic FALLBACK row (§19 검증), never a partial VALID."""


@dataclass(frozen=True)
class LayaAnswer:
    choice: str | None
    score: float | None
    confidence: float
    probabilities: dict[str, float]


@dataclass(frozen=True)
class LayaResult:
    relevance: float
    event_kind: LayaAnswer
    direction: LayaAnswer
    magnitude: LayaAnswer
    risk: LayaAnswer

    @property
    def overall_confidence(self) -> float:
        """Conservative combination (module doc): the weakest of the four closed-answer confidences."""
        return min(self.event_kind.confidence, self.direction.confidence, self.magnitude.confidence, self.risk.confidence)

    @property
    def magnitude_bucket(self) -> int:
        score = self.magnitude.score if self.magnitude.score is not None else 0.0
        return max(0, min(schema.MAX_MAGNITUDE, round(score)))


def _read_unit(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise LayaClassifyError(f"SCHEMA_INVALID: {what} {value!r} is not a probability in [0, 1]")
    return float(value)


def _answer(raw: object, name: str, allowed: tuple[str, ...] | None) -> LayaAnswer:
    """`allowed` = the §19 enum of a choice question (`None` = score question, `score` must be finite)."""
    if not isinstance(raw, dict):
        raise LayaClassifyError(f"SCHEMA_INVALID: answer {name} is not an object")
    choice = raw.get("choice")
    score = raw.get("score")
    if allowed is not None and choice not in allowed:
        raise LayaClassifyError(f"ENUM_INVALID: {name} {choice!r} is outside {allowed}")
    if allowed is None and (
        isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score)
    ):
        raise LayaClassifyError(f"SCHEMA_INVALID: {name} score {score!r} is not a finite number")
    probabilities = raw.get("probabilities") or {}
    if not isinstance(probabilities, dict):
        raise LayaClassifyError(f"SCHEMA_INVALID: {name} probabilities is not an object")
    return LayaAnswer(
        choice=choice,
        score=score,
        confidence=_read_unit(raw.get("confidence"), f"{name} confidence"),
        probabilities=dict(probabilities),
    )


def build_questions() -> dict:
    return {
        "relevance": client.noul_question(RELEVANCE_INSTRUCTIONS),
        "event_kind": client.choice_question(EVENT_KIND_INSTRUCTIONS, list(schema.EVENT_KIND)),
        "direction": client.choice_question(DIRECTION_INSTRUCTIONS, list(schema.DIRECTION)),
        "magnitude": client.score_question(MAGNITUDE_INSTRUCTIONS, MAGNITUDE_LEGEND),
        "risk": client.choice_question(RISK_INSTRUCTIONS, list(schema.RISK)),
    }


def classify(text: str, *, model: str = client.DEFAULT_MODEL, base_url: str = client.DEFAULT_BASE_URL) -> LayaResult:
    """Raises `LayaClassifyError` (class doc) — never returns an unvalidated answer."""
    try:
        answers = client.decide(text, build_questions(), model=model, base_url=base_url)
    except client.OllayaClientError as error:
        family = "TIMEOUT_OR_TRANSPORT" if str(error).startswith(("Ollaya HTTP", "Ollaya connection")) else "SCHEMA_INVALID"
        raise LayaClassifyError(f"{family}: {error}") from None
    relevance = answers.get("relevance")
    if not isinstance(relevance, dict):
        raise LayaClassifyError("SCHEMA_INVALID: answer relevance is not an object")
    return LayaResult(
        relevance=_read_unit(relevance.get("noul"), "relevance"),
        event_kind=_answer(answers.get("event_kind"), "event_kind", schema.EVENT_KIND),
        direction=_answer(answers.get("direction"), "direction", schema.DIRECTION),
        magnitude=_answer(answers.get("magnitude"), "magnitude", None),
        risk=_answer(answers.get("risk"), "risk", schema.RISK),
    )


__all__ = ["LayaAnswer", "LayaClassifyError", "LayaResult", "build_questions", "classify"]
