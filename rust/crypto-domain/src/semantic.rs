//! TEXT classification contract (ARCHITECTURE.md §2 `ClassificationEnvelopeV1` · §4-1 LLM 분류;
//! STRATEGY §19). No IO.
//!
//! The LLM only proposes; the runtime re-validates the outbox against these types before a
//! `TEXT_CLASSIFICATION` envelope reaches the Tape. Fields outside the schema and unknown enum
//! values are refused (`deny_unknown_fields`, closed enums).
use serde::{Deserialize, Serialize};

use crate::error::{ContractError, ensure};
use crate::ids::Digest32;
use crate::num::{E8, Rate, Ts};

/// Maximum `evidence_quotes` (§19).
pub const MAX_EVIDENCE_QUOTES: usize = 3;
/// Maximum `reasoning` length in characters (§19).
pub const MAX_REASONING_CHARS: usize = 400;
/// Largest `magnitude` (0 = no catalyst … 3, §19).
pub const MAX_MAGNITUDE: u8 = 3;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TextEventKind {
    Listing,
    Delisting,
    HackExploit,
    Regulatory,
    EtfFlow,
    ProtocolUpgrade,
    TokenUnlock,
    ExchangeNotice,
    MacroStatement,
    Partnership,
    Other,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TextDirection {
    Positive,
    Negative,
    Mixed,
    Unclear,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TextRisk {
    Unknown,
    Low,
    Medium,
    High,
    Critical,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TextHorizon {
    Intraday,
    Days,
    Weeks,
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum PolicyTone {
    Hawkish,
    Neutral,
    Dovish,
    NotStated,
}

/// Body `EventClassificationV1`, field order fixed evidence → reasoning → conclusions →
/// confidence (§19-2 ③). `confidence` is a Rate e8 in [0, 1] (canonical JSON has no floats).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EventClassificationV1Fields {
    pub evidence_quotes: Vec<String>,
    pub reasoning: String,
    pub event_kind: TextEventKind,
    pub direction: TextDirection,
    pub magnitude: u8,
    pub risk: TextRisk,
    pub horizon: TextHorizon,
    /// Subset of the input `instrument_ids` (checked by the runtime against the input manifest).
    pub affected: Vec<String>,
    pub confidence: Rate,
    pub policy_tone: PolicyTone,
}

fn check_event_classification(fields: &EventClassificationV1Fields) -> Result<(), ContractError> {
    const OBJECT: &str = "EventClassificationV1";
    ensure(
        fields.evidence_quotes.len() <= MAX_EVIDENCE_QUOTES,
        OBJECT,
        "at most 3 evidence_quotes",
    )?;
    ensure(
        fields.reasoning.chars().count() <= MAX_REASONING_CHARS,
        OBJECT,
        "reasoning at most 400 characters",
    )?;
    ensure(
        fields.magnitude <= MAX_MAGNITUDE,
        OBJECT,
        "magnitude in 0..=3",
    )?;
    ensure(
        (0..=E8).contains(&fields.confidence.0),
        OBJECT,
        "confidence in [0, 1]",
    )?;
    ensure(
        fields.event_kind == TextEventKind::MacroStatement
            || fields.policy_tone == PolicyTone::NotStated,
        OBJECT,
        "policy_tone is NOT_STATED outside MACRO_STATEMENT",
    )
}

validated_contract!(
    #[derive(Debug, Clone, PartialEq, Eq)]
    EventClassificationV1,
    EventClassificationV1Fields,
    check_event_classification
);

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ValidationStatus {
    Valid,
    Fallback,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum FallbackReason {
    Timeout,
    SchemaInvalid,
    EnumInvalid,
    QuoteMismatch,
    LowConfidence,
    StaleInput,
    NotCalled,
}

/// Envelope `ClassificationEnvelopeV1` (§19: metadata kept apart from the body).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ClassificationEnvelopeV1Fields {
    pub classification: Option<EventClassificationV1>,
    pub validation_status: ValidationStatus,
    pub fallback_reason: Option<FallbackReason>,
    pub model: String,
    pub prompt_version: String,
    pub input_hash: Digest32,
    pub generated_at: Ts,
    pub available_at: Ts,
    pub expires_at: Ts,
}

fn check_classification_envelope(
    fields: &ClassificationEnvelopeV1Fields,
) -> Result<(), ContractError> {
    const OBJECT: &str = "ClassificationEnvelopeV1";
    let valid = fields.validation_status == ValidationStatus::Valid;
    ensure(
        fields.classification.is_some() == valid,
        OBJECT,
        "classification is set iff VALID (FALLBACK leaves it null, no partial values)",
    )?;
    ensure(
        fields.fallback_reason.is_some() == !valid,
        OBJECT,
        "fallback_reason is set iff FALLBACK",
    )?;
    ensure(
        fields.available_at <= fields.expires_at,
        OBJECT,
        "available_at <= expires_at",
    )
}

validated_contract!(
    #[derive(Debug, Clone, PartialEq, Eq)]
    ClassificationEnvelopeV1,
    ClassificationEnvelopeV1Fields,
    check_classification_envelope
);
