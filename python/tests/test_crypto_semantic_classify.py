"""crypto_semantic.classify decision policy (PLAN I38-d, STRATEGY §19): no network — `laya_classify.classify` and
`ollama_classify.classify` are monkeypatched. Exercises every branch of the escalation/FALLBACK decision table."""

from __future__ import annotations

import pytest

from crypto_semantic import classify as classify_mod
from crypto_semantic import laya_classify, ollama_classify, outbox, schema


def _laya(*, relevance=0.9, event_kind="REGULATORY", direction="POSITIVE", magnitude_score=1.0,
          risk="LOW", confidence=0.9) -> laya_classify.LayaResult:
    answer = lambda choice, score: laya_classify.LayaAnswer(choice=choice, score=score, confidence=confidence, probabilities={})
    return laya_classify.LayaResult(
        relevance=relevance,
        event_kind=answer(event_kind, None),
        direction=answer(direction, None),
        magnitude=answer(None, magnitude_score),
        risk=answer(risk, None),
    )


def test_irrelevant_story_is_valid_with_magnitude_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laya_classify, "classify", lambda *a, **k: _laya(relevance=0.01, magnitude_score=3.0, risk="CRITICAL", confidence=0.2))
    outcome = classify_mod.classify_event("weather report", [], source_id="s", event_id="e1")
    assert outcome.envelope["validation_status"] == "VALID"
    assert outcome.envelope["classification"]["magnitude"] == 0
    assert outcome.envelope["classification"]["direction"] == "UNCLEAR"
    assert outcome.envelope["classification"]["risk"] == "UNKNOWN"
    assert not outcome.escalated


def test_low_confidence_relevant_item_without_escalation_is_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laya_classify, "classify", lambda *a, **k: _laya(confidence=0.1, magnitude_score=0.0, risk="LOW"))
    outcome = classify_mod.classify_event("btc news", ["BTC"], source_id="s", event_id="e2", force_idle=False)
    assert outcome.envelope["validation_status"] == "FALLBACK"
    assert outcome.envelope["fallback_reason"] == "NOT_CALLED"


def test_high_confidence_low_stakes_is_valid_directly_from_laya(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laya_classify, "classify", lambda *a, **k: _laya(confidence=0.9, magnitude_score=1.0, risk="LOW"))
    outcome = classify_mod.classify_event("btc partnership news", ["BTC"], source_id="s", event_id="e3")
    assert outcome.envelope["validation_status"] == "VALID"
    assert outcome.envelope["classification"]["magnitude"] == 1
    assert outcome.envelope["classification"]["evidence_quotes"] == []
    assert not outcome.escalated


def test_high_magnitude_not_idle_is_fallback_not_called(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laya_classify, "classify", lambda *a, **k: _laya(confidence=0.9, magnitude_score=3.0, risk="LOW"))
    outcome = classify_mod.classify_event("btc hack news", ["BTC"], source_id="s", event_id="e4", force_idle=False)
    assert outcome.envelope["validation_status"] == "FALLBACK"
    assert outcome.envelope["fallback_reason"] == "NOT_CALLED"
    assert not outcome.escalated


def test_high_risk_idle_ollama_success_is_valid_with_quotes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laya_classify, "classify", lambda *a, **k: _laya(confidence=0.9, magnitude_score=1.0, risk="CRITICAL"))
    result = ollama_classify.OllamaClassification(
        evidence_quotes=["exchange halts withdrawals"], reasoning="hack reported", event_kind="HACK_EXPLOIT",
        direction="NEGATIVE", magnitude=3, risk="CRITICAL", horizon="INTRADAY", affected=["BTC"],
        confidence=0.95, policy_tone="NOT_STATED",
    )
    monkeypatch.setattr(ollama_classify, "classify", lambda *a, **k: result)
    outcome = classify_mod.classify_event(
        "exchange halts withdrawals after exploit", ["BTC"], source_id="s", event_id="e5", force_idle=True
    )
    assert outcome.envelope["validation_status"] == "VALID"
    assert outcome.envelope["classification"]["risk"] == "CRITICAL"
    assert outcome.envelope["classification"]["evidence_quotes"] == ["exchange halts withdrawals"]
    assert outcome.escalated


def test_ollama_quote_mismatch_is_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laya_classify, "classify", lambda *a, **k: _laya(confidence=0.9, magnitude_score=3.0, risk="LOW"))

    def raise_mismatch(*a, **k):
        raise ollama_classify.OllamaClassifyError("QUOTE_MISMATCH: quote not found verbatim in source text: 'x'")

    monkeypatch.setattr(ollama_classify, "classify", raise_mismatch)
    outcome = classify_mod.classify_event("btc news", ["BTC"], source_id="s", event_id="e6", force_idle=True)
    assert outcome.envelope["validation_status"] == "FALLBACK"
    assert outcome.envelope["fallback_reason"] == "QUOTE_MISMATCH"
    assert outcome.escalated


def test_ollama_low_confidence_result_is_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(laya_classify, "classify", lambda *a, **k: _laya(confidence=0.9, magnitude_score=3.0, risk="LOW"))
    weak = ollama_classify.OllamaClassification(
        evidence_quotes=[], reasoning="unsure", event_kind="OTHER", direction="UNCLEAR", magnitude=2,
        risk="MEDIUM", horizon="UNKNOWN", affected=[], confidence=0.2, policy_tone="NOT_STATED",
    )
    monkeypatch.setattr(ollama_classify, "classify", lambda *a, **k: weak)
    outcome = classify_mod.classify_event("btc news", ["BTC"], source_id="s", event_id="e7", force_idle=True)
    assert outcome.envelope["validation_status"] == "FALLBACK"
    assert outcome.envelope["fallback_reason"] == "LOW_CONFIDENCE"


def test_rate_e8_matches_rust_transparent_i64() -> None:
    assert outbox.rate_e8(0.9) == 90_000_000
    assert outbox.rate_e8(1.0) == 100_000_000
    assert outbox.rate_e8(0.0) == 0


def test_ollama_schema_constrains_affected_to_instrument_ids() -> None:
    doc = schema.ollama_json_schema(["BTC", "ETH"])
    assert doc["properties"]["affected"]["items"]["enum"] == ["BTC", "ETH"]
    assert set(doc["required"]) >= {"evidence_quotes", "reasoning", "event_kind", "confidence"}


def test_ollaya_down_writes_a_fallback_row_instead_of_crashing(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*a, **k):
        raise laya_classify.client.OllayaClientError("Ollaya connection failed: URLError: refused")

    monkeypatch.setattr(laya_classify.client, "decide", refuse)
    outcome = classify_mod.classify_event("btc news", ["BTC"], source_id="s", event_id="e10")
    assert outcome.envelope["validation_status"] == "FALLBACK"
    assert outcome.envelope["fallback_reason"] == "TIMEOUT"


def test_ollaya_choice_outside_the_enum_is_fallback_enum_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = {"choice": "LOW", "confidence": 0.9, "probabilities": {}}
    answers = {
        "relevance": {"noul": 0.9},
        "event_kind": {"choice": "MOONSHOT", "confidence": 0.9, "probabilities": {}},
        "direction": {"choice": "POSITIVE", "confidence": 0.9, "probabilities": {}},
        "magnitude": {"score": 1.0, "confidence": 0.9, "probabilities": {}},
        "risk": answer,
    }
    monkeypatch.setattr(laya_classify.client, "decide", lambda *a, **k: answers)
    outcome = classify_mod.classify_event("btc news", ["BTC"], source_id="s", event_id="e11")
    assert outcome.envelope["validation_status"] == "FALLBACK"
    assert outcome.envelope["fallback_reason"] == "ENUM_INVALID"


def test_ollama_impact_claim_without_a_quote_is_quote_mismatch() -> None:
    payload = {
        "evidence_quotes": [], "reasoning": "", "event_kind": "HACK_EXPLOIT", "direction": "NEGATIVE",
        "magnitude": 3, "risk": "CRITICAL", "horizon": "INTRADAY", "affected": ["BTC"], "confidence": 0.9,
        "policy_tone": "NOT_STATED",
    }
    with pytest.raises(ollama_classify.OllamaClassifyError, match="^QUOTE_MISMATCH"):
        ollama_classify.validate_payload(payload, "exchange hacked", ["BTC"])
