"""§19 enum contract mirrored from `rust/crypto-domain/src/semantic.rs` (single source of truth for the wire
format; this module only restates the closed enums/limits so Python never invents a value the Rust loader would
refuse). Keep in lockstep with `semantic.rs` — a mismatch is caught by `crypto-runtime`'s schema/enum re-validation
at load time (deny_unknown_fields, closed enums), never silently.
"""

from __future__ import annotations

MAX_EVIDENCE_QUOTES = 3
MAX_REASONING_CHARS = 400
MAX_MAGNITUDE = 3

EVENT_KIND = (
    "LISTING", "DELISTING", "HACK_EXPLOIT", "REGULATORY", "ETF_FLOW", "PROTOCOL_UPGRADE",
    "TOKEN_UNLOCK", "EXCHANGE_NOTICE", "MACRO_STATEMENT", "PARTNERSHIP", "OTHER",
)
DIRECTION = ("POSITIVE", "NEGATIVE", "MIXED", "UNCLEAR")
RISK = ("UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL")
HORIZON = ("INTRADAY", "DAYS", "WEEKS", "UNKNOWN")
POLICY_TONE = ("HAWKISH", "NEUTRAL", "DOVISH", "NOT_STATED")

FALLBACK_REASON = (
    "TIMEOUT", "SCHEMA_INVALID", "ENUM_INVALID", "QUOTE_MISMATCH", "LOW_CONFIDENCE", "STALE_INPUT", "NOT_CALLED",
)


def ollama_json_schema(instrument_ids: list[str]) -> dict:
    """JSON Schema for Ollama's ``format`` (structured output): the `EventClassificationV1` body, `affected`
    constrained to the input's own `instrument_ids` (`enum` per item — the model cannot name a symbol outside its
    manifest; the runtime loader re-checks this too, `replay::context::text_ctx`). ``confidence`` is a plain
    ``[0, 1]`` float here (Python converts to the canonical e8 integer before writing the outbox row)."""
    affected_items: dict = {"type": "string", "enum": instrument_ids} if instrument_ids else {"type": "string"}
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "evidence_quotes", "reasoning", "event_kind", "direction", "magnitude", "risk", "horizon",
            "affected", "confidence", "policy_tone",
        ],
        "properties": {
            "evidence_quotes": {
                "type": "array", "maxItems": MAX_EVIDENCE_QUOTES, "items": {"type": "string"},
            },
            "reasoning": {"type": "string", "maxLength": MAX_REASONING_CHARS},
            "event_kind": {"type": "string", "enum": list(EVENT_KIND)},
            "direction": {"type": "string", "enum": list(DIRECTION)},
            "magnitude": {"type": "integer", "minimum": 0, "maximum": MAX_MAGNITUDE},
            "risk": {"type": "string", "enum": list(RISK)},
            "horizon": {"type": "string", "enum": list(HORIZON)},
            "affected": {"type": "array", "items": affected_items},
            "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
            "policy_tone": {"type": "string", "enum": list(POLICY_TONE)},
        },
    }
