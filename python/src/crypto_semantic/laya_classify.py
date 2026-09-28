"""Ollaya (`laya:multilingual`) first pass: §19 enum questions + a relevance probability (STRATEGY §19; PLAN
I38-d). Resident, cheap (~0.7GB, tens of ms, verified live 2026-09-28), never generates evidence quotes or
reasoning — those are Ollama's job (`ollama_classify`) when escalation fires. A relevant-but-low-confidence or
high-stakes reading is a *candidate* for escalation, decided by `classify.classify_event`, not by this module.
"""

from __future__ import annotations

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


def _answer(raw: dict) -> LayaAnswer:
    return LayaAnswer(
        choice=raw.get("choice"),
        score=raw.get("score"),
        confidence=float(raw.get("confidence", 0.0)),
        probabilities=dict(raw.get("probabilities") or {}),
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
    answers = client.decide(text, build_questions(), model=model, base_url=base_url)
    return LayaResult(
        relevance=float(answers["relevance"]["noul"]),
        event_kind=_answer(answers["event_kind"]),
        direction=_answer(answers["direction"]),
        magnitude=_answer(answers["magnitude"]),
        risk=_answer(answers["risk"]),
    )


__all__ = ["LayaAnswer", "LayaResult", "build_questions", "classify"]
