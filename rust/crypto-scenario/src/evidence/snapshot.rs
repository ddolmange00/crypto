//! Owned record contract. The original assessment time is supplied by the enclosing cache;
//! current restore time must not replace it. Canonical static sources are bound without leaks.
use super::*;
use crypto_domain::error::ContractError;
use crypto_domain::snapshot::SnapshotLimits;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EvidenceRecordSnapshot {
    pub provider: EvidenceProvider,
    pub card_side: Side,
    pub verdict: EvidenceVerdict,
    pub unknown_cause: Option<UnknownCause>,
    pub silent_reason: Option<SilentReason>,
    pub inputs: Vec<InputProvenance>,
    pub legacy_source: String,
}

fn require(holds: bool, rule: &'static str) -> Result<(), ContractError> {
    if holds {
        Ok(())
    } else {
        Err(ContractError::Invariant {
            object: "EvidenceRecordSnapshot",
            rule,
        })
    }
}

impl EvidenceRecordSnapshot {
    pub fn capture(record: &EvidenceRecord) -> Self {
        Self {
            provider: record.provider,
            card_side: record.card_side,
            verdict: record.verdict,
            unknown_cause: record.unknown_cause,
            silent_reason: record.silent_reason,
            inputs: record.inputs.clone(),
            legacy_source: record.legacy_source.into(),
        }
    }

    pub fn restore_checked(
        self,
        assessed_at: Ts,
        limits: SnapshotLimits,
    ) -> Result<EvidenceRecord, ContractError> {
        require(
            self.inputs.len() <= limits.max_entries
                && self.legacy_source.len() <= limits.max_string_bytes,
            "caller limits exceeded",
        )?;
        let source = match self.provider {
            EvidenceProvider::Rf3 => RF3_SOURCE,
            EvidenceProvider::Rf4 => RF4_SOURCE,
            EvidenceProvider::Rf6 => RF6_SOURCE,
            _ => {
                return Err(ContractError::Invariant {
                    object: "EvidenceRecordSnapshot",
                    rule: "I48 context requires its original typed frame",
                });
            }
        };
        require(
            self.legacy_source == source,
            "provider legacy source differs",
        )?;
        let expected = expected_inputs(
            self.provider,
            self.verdict,
            self.unknown_cause,
            self.silent_reason,
        )?;
        require(
            self.inputs.len() == expected.len()
                && self.inputs.iter().zip(expected).all(|(input, expected)| {
                    input.input == *expected && input.available_at <= assessed_at
                }),
            "physical admission prefix/order/PIT differs",
        )?;
        Ok(EvidenceRecord {
            provider: self.provider,
            card_side: self.card_side,
            verdict: self.verdict,
            unknown_cause: self.unknown_cause,
            silent_reason: self.silent_reason,
            inputs: self.inputs,
            legacy_source: source,
        })
    }
}

fn expected_inputs(
    provider: EvidenceProvider,
    verdict: EvidenceVerdict,
    unknown: Option<UnknownCause>,
    silent: Option<SilentReason>,
) -> Result<&'static [EvidenceInput], ContractError> {
    use EvidenceInput::{
        CrowdPositioning as C, FundingRate as F, LongShortRatio as L, TakerFlow as T,
    };
    use EvidenceProvider::{Rf3, Rf4, Rf6};
    let full: &'static [_] = match provider {
        Rf3 => &[C, T],
        Rf4 => &[F],
        Rf6 => &[F, L],
        _ => {
            return Err(ContractError::Invariant {
                object: "EvidenceRecordSnapshot",
                rule: "I48 context requires its original typed frame",
            });
        }
    };
    match verdict {
        EvidenceVerdict::Supporting | EvidenceVerdict::Conflicting => {
            require(
                unknown.is_none() && silent.is_none(),
                "directional verdict has a refusal reason",
            )?;
            Ok(full)
        }
        EvidenceVerdict::Silent => {
            require(
                unknown.is_none()
                    && matches!(
                        (provider, silent),
                        (
                            Rf3,
                            Some(
                                SilentReason::NotExtreme
                                    | SilentReason::SignMismatch
                                    | SilentReason::FlowNotFlipped
                            )
                        ) | (Rf4, Some(SilentReason::NotExtreme))
                            | (
                                Rf6,
                                Some(SilentReason::NotExtreme | SilentReason::FundingNotFlat)
                            )
                    ),
                "silent reason impossible for provider",
            )?;
            Ok(full)
        }
        EvidenceVerdict::Unknown => {
            require(silent.is_none(), "unknown verdict has silent reason")?;
            let prefix: Option<&'static [_]> = match (provider, unknown) {
                (Rf3, Some(UnknownCause::InputMissing(C) | UnknownCause::NotYetAvailable(C))) => {
                    Some(&[])
                }
                (
                    Rf3,
                    Some(
                        UnknownCause::CapabilityNotReady(Capability::Trade)
                        | UnknownCause::InputMissing(T)
                        | UnknownCause::NotYetAvailable(T),
                    ),
                ) => Some(&[C]),
                (Rf3, Some(UnknownCause::InvalidInput(C | T))) => Some(&[C, T]),
                (
                    Rf4 | Rf6,
                    Some(
                        UnknownCause::CapabilityNotReady(Capability::Funding)
                        | UnknownCause::InputMissing(F)
                        | UnknownCause::NotYetAvailable(F),
                    ),
                ) => Some(&[]),
                (Rf6, Some(UnknownCause::InputMissing(L) | UnknownCause::NotYetAvailable(L))) => {
                    Some(&[F])
                }
                (Rf6, Some(UnknownCause::InvalidInput(L))) => Some(&[F, L]),
                _ => None,
            };
            prefix.ok_or(ContractError::Invariant {
                object: "EvidenceRecordSnapshot",
                rule: "unknown cause impossible for provider",
            })
        }
    }
}
