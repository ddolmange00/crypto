use super::*;
use crate::kernel::event::{EnvelopeFacts, EventPayload, PositioningFact, build_envelope};
use crate::replay::context::{
    ContextSwitches, FundingPoint, live_funding::FundingView, step::read_context_view,
};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Rate};
use crypto_domain::symbol::{Side, Venue};
use crypto_scenario::evidence::{EvidenceProvider, EvidenceVerdict};

fn observation(minute: i64, crowd: i64, top: i64, receipt: Ts, seq: u64) -> PositioningEvent {
    let fact = PositioningFact {
        snapshot_at: Ts(minute * Dur::MINUTE.0),
        crowd: Rate(crowd),
        top: Rate(top),
        received_at: receipt,
    };
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: Some(fact.snapshot_at),
            available_at: fact.availability().unwrap(),
            ingest_seq: Some(seq),
            provenance: Provenance::ADirect,
        },
        &EventPayload::Positioning(fact),
    )
    .unwrap();
    PositioningEvent { envelope, fact }
}

#[test]
fn native_join_drives_existing_rf6_only_after_consuming_cut_without_query_coverage() {
    let receipt = Ts(Dur::MINUTE.0 + Dur::SECOND.0);
    let cut = Ts(2 * Dur::MINUTE.0);
    let seed = ContextSeries {
        funding: vec![FundingPoint {
            funding_time: Ts(0),
            admitted_at: Ts(0),
            interval: Dur(8 * Dur::HOUR.0),
            rate: Rate(0),
        }],
        funding_coverage: vec![(Ts(0), Ts(Dur::HOUR.0))],
        ..ContextSeries::default()
    };
    let tail = PositioningTail::default()
        .prepare(
            &[observation(0, 300_000_000, 100_000_000, receipt, 4)],
            &seed,
            Symbol::BTC,
            cut,
        )
        .unwrap()
        .unwrap();
    let read = |at| {
        read_context_view(
            &seed,
            FundingView::seed(&seed),
            tail.view(&seed),
            ContextSwitches::V3_INITIAL,
            at,
            Dur(8 * Dur::HOUR.0),
        )
        .unwrap()
    };
    let rf6 = |reading: super::super::ContextReading, side| {
        reading
            .providers
            .into_iter()
            .find(|r| r.provider == EvidenceProvider::Rf6 && r.card_side == side)
            .unwrap()
            .verdict
    };
    assert_eq!(rf6(read(receipt), Side::Long), EvidenceVerdict::Unknown);
    assert_eq!(rf6(read(cut), Side::Long), EvidenceVerdict::Conflicting);
    assert_eq!(rf6(read(cut), Side::Short), EvidenceVerdict::Supporting);
    assert!(!tail.view(&seed).is_covered(cut));
    assert_eq!(
        rf6(
            read(Ts(ContextPolicy::INITIAL.positioning_max_age.0 + 1)),
            Side::Long
        ),
        EvidenceVerdict::Unknown
    );
}

#[test]
fn joined_native_identity_reordered_arrivals_json_restore_and_conflicts_are_checked() {
    let seed = ContextSeries::default();
    let at = Ts(20 * Dur::MINUTE.0);
    let tail = PositioningTail::default()
        .prepare(
            &[
                observation(10, 150_000_000, 100_000_000, at, 1),
                observation(0, 200_000_000, 100_000_000, at, 2),
            ],
            &seed,
            Symbol::BTC,
            at,
        )
        .unwrap()
        .unwrap();
    let saved = tail.capture_snapshot(at).unwrap();
    let limits = saved.budget_usage().unwrap();
    let restored = PositioningTail::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved).unwrap()).unwrap(),
        &seed,
        Symbol::BTC,
        at,
        limits,
    )
    .unwrap();
    assert_eq!(
        restored
            .view(&seed)
            .points(at, 2)
            .last()
            .unwrap()
            .snapshot_at,
        Ts(10 * Dur::MINUTE.0)
    );
    let repeated = restored
        .prepare(
            &[observation(10, 150_000_000, 100_000_000, Ts(at.0 + 1), 3)],
            &seed,
            Symbol::BTC,
            Ts(at.0 + 1),
        )
        .unwrap()
        .unwrap();
    assert_eq!(repeated.capture_snapshot(at).unwrap(), saved);
    assert!(
        restored
            .prepare(
                &[observation(10, 150_000_001, 100_000_000, at, 3)],
                &seed,
                Symbol::BTC,
                at
            )
            .is_err()
    );
    for damage in 0..4 {
        let mut dto = saved.clone();
        match damage {
            0 => dto.rows.reverse(),
            1 => dto.rows[0].admitted_cut.0 -= 1,
            2 => dto.rows[0].event.fact.top.0 = 0,
            _ => dto.rows[0].event.envelope.ingest_seq = None,
        }
        assert!(
            PositioningTail::restore_snapshot_checked(dto, &seed, Symbol::BTC, at, limits).is_err()
        );
    }
    assert!(
        PositioningTail::restore_snapshot_checked(
            saved,
            &seed,
            Symbol::BTC,
            at,
            SnapshotLimits {
                max_entries: 1,
                ..limits
            }
        )
        .is_err()
    );
}
