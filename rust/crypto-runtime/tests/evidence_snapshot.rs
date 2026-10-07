use crypto_domain::capability::{Capability, CapabilityMask, MaskState};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Rate, Ts};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Side;
use crypto_scenario::evidence::{
    CrowdPositioning, EvidenceContext, EvidenceInput, EvidenceInputs, EvidencePolicy,
    EvidenceProvider, EvidenceRecordSnapshot, EvidenceVerdict, Reading, SilentReason, TakerFlow,
    UnknownCause, evaluate_evidence,
};

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 8,
        max_string_bytes: 1024,
    }
}

fn ready() -> CapabilityMask {
    CapabilityMask {
        entries: [
            (Capability::Trade, MaskState::Ready),
            (Capability::Funding, MaskState::Ready),
        ]
        .into_iter()
        .collect(),
    }
}

fn reading<T>(value: T) -> Reading<T> {
    Reading {
        value,
        available_at: Ts(10),
        provenance: Provenance::ADirect,
    }
}

fn inputs() -> EvidenceInputs {
    EvidenceInputs {
        crowd: Some(reading(CrowdPositioning {
            crowd_lsr: Rate(400_000_000),
            top_lsr: Rate(100_000_000),
            divergence_z_f64: 3.0,
        })),
        taker_flow: Some(reading(TakerFlow { delta_z_f64: -1.0 })),
        funding_rate: Some(reading(Rate(0))),
        long_short_ratio: Some(reading(Rate(300_000_000))),
    }
}

#[test]
fn native_records_preserve_physical_admission_prefix_and_historical_time() -> TestResult {
    let mut cases = vec![EvidenceInputs::default(), inputs()];
    let mut future = inputs();
    future.crowd.as_mut().ok_or("crowd")?.available_at = Ts(31);
    cases.push(future);
    let mut future = inputs();
    future.taker_flow.as_mut().ok_or("flow")?.available_at = Ts(31);
    cases.push(future);
    let mut future = inputs();
    future.funding_rate.as_mut().ok_or("funding")?.available_at = Ts(31);
    cases.push(future);
    let mut future = inputs();
    future
        .long_short_ratio
        .as_mut()
        .ok_or("ratio")?
        .available_at = Ts(31);
    cases.push(future);
    let mut invalid = inputs();
    invalid
        .crowd
        .as_mut()
        .ok_or("crowd")?
        .value
        .divergence_z_f64 = f64::NAN;
    cases.push(invalid);
    let mut invalid = inputs();
    invalid.taker_flow.as_mut().ok_or("flow")?.value.delta_z_f64 = f64::INFINITY;
    cases.push(invalid);
    let mut invalid = inputs();
    invalid.long_short_ratio.as_mut().ok_or("ratio")?.value = Rate(0);
    cases.push(invalid);
    let mut not_flat = inputs();
    not_flat.funding_rate.as_mut().ok_or("funding")?.value = Rate(60_000);
    cases.push(not_flat);
    let policy = EvidencePolicy::INITIAL;
    for mask in [ready(), CapabilityMask::default()] {
        for inputs in &cases {
            for side in [Side::Long, Side::Short] {
                for provider in [
                    EvidenceProvider::Rf3,
                    EvidenceProvider::Rf4,
                    EvidenceProvider::Rf6,
                ] {
                    let record = evaluate_evidence(
                        provider,
                        &EvidenceContext {
                            card_side: side,
                            decision_at: Ts(30),
                            mask: &mask,
                            inputs,
                            policy: &policy,
                        },
                    );
                    let dto = EvidenceRecordSnapshot::capture(&record);
                    let wire = serde_json::to_vec(&dto)?;
                    let decoded: EvidenceRecordSnapshot = serde_json::from_slice(&wire)?;
                    assert_eq!(record, decoded.restore_checked(Ts(30), limits())?);
                }
            }
        }
    }
    // Native Admission rejects a future reading before recording its provenance. Restore keeps
    // the admitted prefix and original UNKNOWN, even when a later wall clock would admit it.
    let record = evaluate_evidence(
        EvidenceProvider::Rf3,
        &EvidenceContext {
            card_side: Side::Long,
            decision_at: Ts(30),
            mask: &ready(),
            inputs: &cases[3],
            policy: &policy,
        },
    );
    assert_eq!(
        record.unknown_cause,
        Some(UnknownCause::NotYetAvailable(EvidenceInput::TakerFlow))
    );
    assert_eq!(record.inputs.len(), 1);
    assert_eq!(
        record,
        EvidenceRecordSnapshot::capture(&record).restore_checked(Ts(30), limits())?
    );
    Ok(())
}

#[test]
fn malformed_source_cause_prefix_pit_and_bounds_are_refused() -> TestResult {
    let record = evaluate_evidence(
        EvidenceProvider::Rf3,
        &EvidenceContext {
            card_side: Side::Long,
            decision_at: Ts(30),
            mask: &ready(),
            inputs: &inputs(),
            policy: &EvidencePolicy::INITIAL,
        },
    );
    let dto = EvidenceRecordSnapshot::capture(&record);
    let mut bad = dto.clone();
    bad.legacy_source.push('x');
    assert!(bad.restore_checked(Ts(30), limits()).is_err());
    let mut bad = dto.clone();
    bad.silent_reason = Some(SilentReason::NotExtreme);
    assert!(bad.restore_checked(Ts(30), limits()).is_err());
    let mut bad = dto.clone();
    bad.inputs.reverse();
    assert!(bad.restore_checked(Ts(30), limits()).is_err());
    let mut bad = dto.clone();
    bad.inputs[0].available_at = Ts(31);
    assert!(bad.restore_checked(Ts(30), limits()).is_err());
    let mut bad = dto.clone();
    bad.verdict = EvidenceVerdict::Unknown;
    bad.unknown_cause = Some(UnknownCause::InvalidInput(EvidenceInput::FundingRate));
    assert!(bad.restore_checked(Ts(30), limits()).is_err());
    assert!(dto.clone().restore_checked(Ts(9), limits()).is_err());
    assert!(
        dto.clone()
            .restore_checked(
                Ts(30),
                SnapshotLimits {
                    max_entries: 1,
                    ..limits()
                }
            )
            .is_err()
    );
    assert!(
        dto.restore_checked(
            Ts(30),
            SnapshotLimits {
                max_string_bytes: 1,
                ..limits()
            }
        )
        .is_err()
    );
    Ok(())
}
