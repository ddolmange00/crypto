use super::*;
use crate::kernel::event::{EnvelopeFacts, build_envelope};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Dur, Vol};
const MIN: i64 = Dur::MINUTE.0;
fn oi(at: i64, receipt: i64, seq: u64) -> Result<LiquidationEvent, Box<dyn std::error::Error>> {
    let fact = LiquidationFact::OpenInterest {
        snapshot_at: Ts(at),
        open_interest: Vol(100_000_000),
        received_at: Ts(receipt),
    };
    Ok(LiquidationEvent {
        envelope: build_envelope(
            EnvelopeFacts {
                venue: fact.venue(),
                symbol: Some(Symbol::BTC),
                source_event_time: Some(fact.source_time()),
                available_at: fact.availability()?,
                ingest_seq: Some(seq),
                provenance: Provenance::ADirect,
            },
            &EventPayload::Liquidation(fact),
        )?,
        fact,
    })
}
fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 1000,
    }
}
#[test]
fn native_tail_json_preserves_first_receipt_cut_and_refuses_damage_and_budget()
-> Result<(), Box<dyn std::error::Error>> {
    let first = oi(0, 2 * MIN, 1)?;
    let owner = LiquidationTail::default()
        .prepare(&[first.clone()], &[], Symbol::BTC, Ts(3 * MIN), Some(Ts(0)))?
        .ok_or("owner")?;
    let saved = owner.capture_snapshot(Ts(4 * MIN))?;
    let cold = LiquidationTail::restore_snapshot_checked(
        serde_json::from_slice(&serde_json::to_vec(&saved)?)?,
        Symbol::BTC,
        Ts(4 * MIN),
        limits(),
    )?;
    assert_eq!(cold.inputs().oi[0].admitted_at, Ts(3 * MIN));
    let repeated = cold
        .prepare(
            &[oi(0, 4 * MIN, 2)?],
            &[],
            Symbol::BTC,
            Ts(5 * MIN),
            Some(Ts(0)),
        )?
        .ok_or("repeat")?;
    let rows = repeated.capture_snapshot(Ts(5 * MIN))?.rows;
    assert_eq!(rows[0].envelope.received_at, Ts(2 * MIN));
    assert_eq!(rows[0].admitted_cut, Ts(3 * MIN));
    for damage in 0..4 {
        let mut bad = saved.clone();
        match damage {
            0 => bad.rows[0].admitted_cut = Ts(MIN),
            1 => bad.rows[0].envelope.received_at = Ts(MIN),
            2 => bad.rows.push(bad.rows[0].clone()),
            _ => bad.rows[0].envelope.symbol = Some(Symbol::ETH),
        };
        assert!(
            LiquidationTail::restore_snapshot_checked(bad, Symbol::BTC, Ts(4 * MIN), limits())
                .is_err()
        );
    }
    assert!(
        LiquidationTail::restore_snapshot_checked(
            saved.clone(),
            Symbol::BTC,
            Ts(4 * MIN),
            SnapshotLimits {
                max_entries: 0,
                ..limits()
            }
        )
        .is_err()
    );
    assert_eq!(
        serde_json::to_vec(&saved)?,
        serde_json::to_vec(&cold.capture_snapshot(Ts(4 * MIN))?)?
    );
    Ok(())
}
#[test]
fn native_tail_retains_original_sources_needed_by_last_processed_interval_and_venue_age()
-> Result<(), Box<dyn std::error::Error>> {
    let source = oi(0, MIN, 1)?;
    let owner = LiquidationTail::default()
        .prepare(&[source], &[], Symbol::BTC, Ts(2 * MIN), Some(Ts(0)))?
        .ok_or("first")?;
    let owner = owner
        .prepare(
            &[oi(10 * MIN, 11 * MIN, 2)?],
            &[],
            Symbol::BTC,
            Ts(12 * MIN),
            Some(Ts(10 * MIN)),
        )?
        .ok_or("advanced")?;
    let saved = owner.capture_snapshot(Ts(12 * MIN))?;
    assert_eq!(saved.rows.len(), 1);
    assert_eq!(saved.retained_from, Some(Ts(3 * MIN)));
    owner.validate_retention(Ts(10 * MIN))?;
    assert!(owner.validate_retention(Ts(5 * MIN)).is_err());
    Ok(())
}
