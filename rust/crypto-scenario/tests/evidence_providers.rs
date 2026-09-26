//! Evidence providers RF3 · RF4 · RF6 (STRATEGY §15 D-19, PLAN I27 C50-09): card-side verdicts
//! with provenance, UNKNOWN for missing or not-yet-available inputs (I13), never a size (I14).
use std::collections::BTreeMap;

use crypto_domain::capability::{Capability, CapabilityMask, MaskState};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Rate, Ts};
use crypto_domain::symbol::Side;
use crypto_scenario::evidence::{
    CrowdPositioning, EvidenceContext, EvidenceInput, EvidenceInputs, EvidencePolicy,
    EvidenceProvider, EvidenceRecord, EvidenceVerdict, Reading, SilentReason, TakerFlow,
    UnknownCause, evaluate_evidence,
};

const DECISION_AT: Ts = Ts(1_758_758_400_000_000);
const POLICY: EvidencePolicy = EvidencePolicy::INITIAL;

fn mask(ready: &[Capability]) -> CapabilityMask {
    let mut entries = BTreeMap::new();
    for capability in [Capability::Ohlcv1m, Capability::Funding, Capability::Trade] {
        let state = if ready.contains(&capability) {
            MaskState::Ready
        } else {
            MaskState::Missing
        };
        entries.insert(capability, state);
    }
    CapabilityMask { entries }
}

fn reading<T>(value: T) -> Option<Reading<T>> {
    Some(Reading {
        value,
        available_at: DECISION_AT,
        provenance: Provenance::ADirect,
    })
}

/// `Rate` of `e8` (1e-8 units; the literal's decimal value is in the comment at each use).
const fn rate(e8: i64) -> Rate {
    Rate(e8)
}

fn evaluate(
    provider: EvidenceProvider,
    side: Side,
    inputs: &EvidenceInputs,
    mask: &CapabilityMask,
) -> EvidenceRecord {
    let context = EvidenceContext {
        card_side: side,
        decision_at: DECISION_AT,
        mask,
        inputs,
        policy: &POLICY,
    };
    evaluate_evidence(provider, &context)
}

fn verdicts(
    provider: EvidenceProvider,
    inputs: &EvidenceInputs,
) -> (EvidenceVerdict, EvidenceVerdict) {
    let full = mask(&[Capability::Ohlcv1m, Capability::Funding, Capability::Trade]);
    (
        evaluate(provider, Side::Long, inputs, &full).verdict,
        evaluate(provider, Side::Short, inputs, &full).verdict,
    )
}

const SHORT_FADE: (EvidenceVerdict, EvidenceVerdict) =
    (EvidenceVerdict::Conflicting, EvidenceVerdict::Supporting);
const LONG_FADE: (EvidenceVerdict, EvidenceVerdict) =
    (EvidenceVerdict::Supporting, EvidenceVerdict::Conflicting);
const SILENT: (EvidenceVerdict, EvidenceVerdict) =
    (EvidenceVerdict::Silent, EvidenceVerdict::Silent);

#[test]
fn h1_capability_tier_yields_unknown_never_a_neutral_reading() {
    // H1 tier: OHLCV only (ARCHITECTURE §3-10); funding, OI, taker flow and LSR are not in the lake.
    let h1 = mask(&[Capability::Ohlcv1m]);
    let none = EvidenceInputs::default();
    for provider in [
        EvidenceProvider::Rf3,
        EvidenceProvider::Rf4,
        EvidenceProvider::Rf6,
    ] {
        let record = evaluate(provider, Side::Long, &none, &h1);
        assert_eq!(record.verdict, EvidenceVerdict::Unknown, "{provider:?}");
        assert!(record.inputs.is_empty());
    }
    // A funding value handed in while the capability is MISSING is not trusted either.
    let stray = EvidenceInputs {
        funding_rate: reading(rate(100_000 /* 0.001 */)),
        ..EvidenceInputs::default()
    };
    let record = evaluate(EvidenceProvider::Rf4, Side::Long, &stray, &h1);
    assert_eq!(
        record.unknown_cause,
        Some(UnknownCause::CapabilityNotReady(Capability::Funding))
    );
}

#[test]
fn rf4_funding_extreme_is_inclusive_and_points_against_the_paying_side() {
    // RF4 detectors.py:193-251: |funding| >= 0.0005; positive = longs pay → fade short.
    let funding = |text: i64| EvidenceInputs {
        funding_rate: reading(rate(text)),
        ..EvidenceInputs::default()
    };
    assert_eq!(
        verdicts(EvidenceProvider::Rf4, &funding(50_000 /* 0.0005 */)),
        SHORT_FADE
    );
    assert_eq!(
        verdicts(EvidenceProvider::Rf4, &funding(-50_000 /* -0.0005 */)),
        LONG_FADE
    );
    assert_eq!(
        verdicts(EvidenceProvider::Rf4, &funding(49_999 /* 0.00049999 */)),
        SILENT
    );
}

#[test]
fn rf6_lsr_extreme_counts_only_while_funding_is_flat() {
    // RF6 detectors.py:170-238: LSR >= 2.5 short / <= 0.4 long, |funding| <= 0.00005.
    let inputs = |lsr: i64, funding: i64| EvidenceInputs {
        funding_rate: reading(rate(funding)),
        long_short_ratio: reading(rate(lsr)),
        ..EvidenceInputs::default()
    };
    assert_eq!(
        verdicts(
            EvidenceProvider::Rf6,
            &inputs(250_000_000 /* 2.5 */, 5_000 /* 0.00005 */)
        ),
        SHORT_FADE
    );
    assert_eq!(
        verdicts(
            EvidenceProvider::Rf6,
            &inputs(40_000_000 /* 0.4 */, -5_000 /* -0.00005 */)
        ),
        LONG_FADE
    );
    assert_eq!(
        verdicts(
            EvidenceProvider::Rf6,
            &inputs(120_000_000 /* 1.2 */, 0 /* 0 */)
        ),
        SILENT
    );
    let full = mask(&[Capability::Funding]);
    let record = evaluate(
        EvidenceProvider::Rf6,
        Side::Short,
        &inputs(300_000_000 /* 3 */, 6_000 /* 0.00006 */),
        &full,
    );
    assert_eq!(record.silent_reason, Some(SilentReason::FundingNotFlat));
}

fn crowd(crowd_lsr: i64, top_lsr: i64, z: f64, flow_z: f64) -> EvidenceInputs {
    EvidenceInputs {
        crowd: reading(CrowdPositioning {
            crowd_lsr: rate(crowd_lsr),
            top_lsr: rate(top_lsr),
            divergence_z_f64: z,
        }),
        taker_flow: reading(TakerFlow {
            delta_z_f64: flow_z,
        }),
        ..EvidenceInputs::default()
    }
}

#[test]
fn rf3_needs_extreme_same_sign_divergence_and_a_flow_flip() {
    // RF3 detectors.py:237-283: |z| >= 2.0, div and z same sign, flow strictly past 0 to the fade.
    assert_eq!(
        verdicts(
            EvidenceProvider::Rf3,
            &crowd(
                200_000_000, /* 2.0 */
                120_000_000, /* 1.2 */
                2.0,
                -0.1
            )
        ),
        SHORT_FADE
    );
    assert_eq!(
        verdicts(
            EvidenceProvider::Rf3,
            &crowd(
                80_000_000,  /* 0.8 */
                130_000_000, /* 1.3 */
                -2.5,
                0.4
            )
        ),
        LONG_FADE
    );
    let full = mask(&[Capability::Trade]);
    let reason = |inputs: EvidenceInputs| {
        evaluate(EvidenceProvider::Rf3, Side::Long, &inputs, &full).silent_reason
    };
    assert_eq!(
        reason(crowd(
            200_000_000, /* 2.0 */
            120_000_000, /* 1.2 */
            1.99,
            -1.0
        )),
        Some(SilentReason::NotExtreme)
    );
    assert_eq!(
        reason(crowd(
            200_000_000, /* 2.0 */
            120_000_000, /* 1.2 */
            -2.5,
            -1.0
        )),
        Some(SilentReason::SignMismatch)
    );
    assert_eq!(
        reason(crowd(
            200_000_000, /* 2.0 */
            120_000_000, /* 1.2 */
            2.5,
            0.0
        )),
        Some(SilentReason::FlowNotFlipped)
    );
}

#[test]
fn a_reading_published_after_the_decision_is_unknown_not_used() {
    // PIT: available_at > decision_at would be lookahead (S0).
    let late = EvidenceInputs {
        funding_rate: Some(Reading {
            value: rate(100_000 /* 0.001 */),
            available_at: Ts(DECISION_AT.0 + 1),
            provenance: Provenance::ADirect,
        }),
        ..EvidenceInputs::default()
    };
    let record = evaluate(
        EvidenceProvider::Rf4,
        Side::Long,
        &late,
        &mask(&[Capability::Funding]),
    );
    assert_eq!(record.verdict, EvidenceVerdict::Unknown);
    assert_eq!(
        record.unknown_cause,
        Some(UnknownCause::NotYetAvailable(EvidenceInput::FundingRate))
    );
}

#[test]
fn a_verdict_carries_the_provenance_of_every_input_it_used() {
    let inputs = crowd(
        200_000_000, /* 2.0 */
        120_000_000, /* 1.2 */
        3.0,
        -0.5,
    );
    let record = evaluate(
        EvidenceProvider::Rf3,
        Side::Short,
        &inputs,
        &mask(&[Capability::Trade]),
    );
    let used: Vec<(EvidenceInput, Ts, Provenance)> = record
        .inputs
        .iter()
        .map(|input| (input.input, input.available_at, input.provenance))
        .collect();
    assert_eq!(
        used,
        [
            (
                EvidenceInput::CrowdPositioning,
                DECISION_AT,
                Provenance::ADirect
            ),
            (EvidenceInput::TakerFlow, DECISION_AT, Provenance::ADirect),
        ]
    );
    assert!(record.legacy_source.contains("RF3_crowd_fade_scalp"));
}
