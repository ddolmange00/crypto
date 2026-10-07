use super::*;
use crate::kernel::event::{EnvelopeFacts, EventPayload, FundingFact, build_envelope};
use crate::replay::context::ContextSwitches;
use crate::replay::context::step::{read_context_view, read_funding_cost_view};
use crypto_domain::capability::CapabilityState;
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Rate};
use crypto_domain::symbol::Venue;

fn observation(hour: i64, rate: i64, receipt: Ts, sequence: u64) -> FundingEvent {
    let fact = FundingFact {
        funding_time: Ts(hour * Dur::HOUR.0),
        rate: Rate(rate),
        interval: Dur(8 * Dur::HOUR.0),
        received_at: receipt,
    };
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: Some(fact.funding_time),
            available_at: fact.availability().unwrap(),
            ingest_seq: Some(sequence),
            provenance: Provenance::ADirect,
        },
        &EventPayload::Funding(fact),
    )
    .unwrap();
    FundingEvent { envelope, fact }
}

#[test]
fn same_live_owner_prices_costs_and_evidence_only_after_actual_consuming_cut() {
    let receipt = Ts(8 * Dur::HOUR.0 + Dur::SECOND.0);
    let cut = Ts(receipt.0 + Dur::MINUTE.0);
    let seed = ContextSeries {
        funding_coverage: vec![(Ts(0), Ts(24 * Dur::HOUR.0))],
        ..ContextSeries::default()
    };
    let event = observation(8, -20_000, receipt, 4);
    let tail = FundingTail::default()
        .prepare(&[event], &seed, Symbol::BTC, cut)
        .unwrap()
        .unwrap();
    let switches = ContextSwitches::V3_INITIAL;
    assert_eq!(
        read_funding_cost_view(tail.view(&seed), switches, receipt, Dur(8 * Dur::HOUR.0)),
        (CapabilityState::Missing, None)
    );
    let cost = read_funding_cost_view(tail.view(&seed), switches, cut, Dur(8 * Dur::HOUR.0));
    let context = read_context_view(
        &seed,
        tail.view(&seed),
        super::super::live_positioning::PositioningView::seed(&seed),
        switches,
        cut,
        Dur(8 * Dur::HOUR.0),
    )
    .unwrap();
    assert_eq!(cost, (CapabilityState::Ready, Some(Rate(-20_000))));
    assert_eq!(context.funding, Some(cost.0));
    assert_eq!(context.funding_per_interval, cost.1);
    let uncovered = ContextSeries::default();
    assert_eq!(
        read_funding_cost_view(tail.view(&uncovered), switches, cut, Dur(8 * Dur::HOUR.0)),
        (CapabilityState::Ready, Some(Rate(-20_000)))
    );
    assert_eq!(tail.view(&uncovered).points_after(Ts(0), cut).count(), 1);
    assert!(!tail.view(&uncovered).is_covered(cut));
    assert_eq!(
        read_funding_cost_view(
            tail.view(&uncovered),
            switches,
            Ts(16 * Dur::HOUR.0 + ContextPolicy::INITIAL.funding_grace.0 + 1),
            Dur(8 * Dur::HOUR.0),
        ),
        (CapabilityState::Stale, None)
    );
}

#[test]
fn original_receipt_and_cut_survive_reordered_arrival_snapshot_and_conflict_refusal() {
    let seed = ContextSeries::default();
    let at = Ts(17 * Dur::HOUR.0);
    let recent = observation(16, 200, at, 1);
    let older = observation(8, 100, at, 2);
    let tail = FundingTail::default()
        .prepare(&[recent, older], &seed, Symbol::BTC, at)
        .unwrap()
        .unwrap();
    assert_eq!(tail.view(&seed).latest(at).unwrap().rate, Rate(200));
    let saved = tail.capture_snapshot(at).unwrap();
    let limits = saved.budget_usage().unwrap();
    assert!(
        FundingTail::restore_snapshot_checked(
            saved.clone(),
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
    let mut malformed = saved.clone();
    malformed.rows[0].admitted_cut = Ts(at.0 - 1);
    assert!(
        FundingTail::restore_snapshot_checked(malformed, &seed, Symbol::BTC, at, limits).is_err()
    );
    let wire = serde_json::to_vec(&saved).unwrap();
    let restored = FundingTail::restore_snapshot_checked(
        serde_json::from_slice(&wire).unwrap(),
        &seed,
        Symbol::BTC,
        at,
        limits,
    )
    .unwrap();
    let duplicate = observation(16, 200, Ts(at.0 + 1), 3);
    let unchanged = restored
        .prepare(&[duplicate], &seed, Symbol::BTC, Ts(at.0 + 1))
        .unwrap()
        .unwrap();
    assert_eq!(unchanged.capture_snapshot(at).unwrap(), saved);
    assert!(
        restored
            .prepare(&[observation(16, 201, at, 4)], &seed, Symbol::BTC, at)
            .is_err()
    );
    assert_eq!(restored.capture_snapshot(at).unwrap(), saved);
    let mut duplicate = saved.clone();
    duplicate.rows.push(duplicate.rows[1].clone());
    assert!(
        FundingTail::restore_snapshot_checked(
            duplicate,
            &seed,
            Symbol::BTC,
            at,
            SnapshotLimits {
                max_entries: 10,
                max_string_bytes: 1000
            }
        )
        .is_err()
    );
}

#[test]
fn settled_retention_keeps_latest_cost_source_and_ignores_archived_retransmission() {
    let seed = ContextSeries::default();
    let mut tail = FundingTail::default();
    for hour in (8..=96).step_by(8) {
        let at = Ts(hour * Dur::HOUR.0);
        tail = tail
            .prepare(
                &[observation(hour, hour, at, hour as u64)],
                &seed,
                Symbol::BTC,
                at,
            )
            .unwrap()
            .unwrap();
    }
    let at = Ts(96 * Dur::HOUR.0);
    tail.retain_after_settlement(at, at);
    let saved = tail.capture_snapshot(at).unwrap();
    assert_eq!(saved.sealed_through, Some(Ts(40 * Dur::HOUR.0)));
    assert_eq!(
        saved.rows.first().unwrap().event.fact.funding_time,
        Ts(48 * Dur::HOUR.0)
    );
    assert_eq!(tail.view(&seed).latest(at).unwrap().rate, Rate(96));
    let unchanged = tail
        .prepare(&[observation(8, 8, at, 100)], &seed, Symbol::BTC, at)
        .unwrap()
        .unwrap();
    assert_eq!(unchanged.capture_snapshot(at).unwrap(), saved);
}
