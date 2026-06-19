"""Speech and social shock bias component."""

from __future__ import annotations

from typing import Mapping, Sequence

from engine.observe.analysis.event_hierarchy import event_is_active
from engine.observe.analysis.market_bias.types import BiasComponentResult
from engine.observe.analysis.market_bias.utils import confidence_from_score, safe_float


HIGH_IMPACT_PEOPLE = {"powell", "fed chair", "trump", "elon musk", "musk"}
CRITICAL_TOPICS = {"exchange_halt", "stablecoin_depeg", "major_hack", "regulatory_ban"}


def score_speech_or_social(
    events: Sequence[Mapping[str, object]],
    component_name: str,
) -> BiasComponentResult:
    score = 0
    reasons: list[str] = []
    components: dict[str, int] = {}
    stand_down = False

    for event in events:
        if not event_is_active(event):
            continue
        speaker = str(event.get("speaker") or event.get("author") or "").lower()
        topic = str(event.get("topic") or "").lower()
        direction = str(event.get("direction") or "").lower()
        impact = int(safe_float(event.get("impact"), 1))
        sentiment = safe_float(event.get("sentiment"), 0.0)
        is_major_person = any(name in speaker for name in HIGH_IMPACT_PEOPLE)
        base = 6 + max(0, impact - 2) * 3 + (6 if is_major_person else 0)
        if topic in CRITICAL_TOPICS:
            stand_down = True
            components[f"{component_name}_critical"] = (
                components.get(f"{component_name}_critical", 0) - 30
            )
            reasons.append(f"{component_name} critical shock: {topic}")
            continue
        if direction == "risk_on" or sentiment >= 0.7:
            score += base
            components[f"{component_name}_risk_on"] = (
                components.get(f"{component_name}_risk_on", 0) + base
            )
            reasons.append(f"{component_name} risk-on: {speaker or topic or 'headline'}")
        elif direction == "risk_off" or sentiment <= -0.7:
            score -= base
            components[f"{component_name}_risk_off"] = (
                components.get(f"{component_name}_risk_off", 0) - base
            )
            reasons.append(f"{component_name} risk-off: {speaker or topic or 'headline'}")

    return BiasComponentResult(
        name=component_name,
        score=score,
        confidence=confidence_from_score(score, stand_down=stand_down),
        stand_down=stand_down,
        reasons=tuple(reasons),
        components=components,
    )
