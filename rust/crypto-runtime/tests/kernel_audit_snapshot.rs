#![allow(clippy::unwrap_used)]

use crypto_domain::ids::{Digest32, EventId};
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_runtime::funnel::FunnelLedgerSnapshot;
use crypto_runtime::kernel::quarantine::{FaultPlan, Guarded, QuarantineBook};

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 1024,
    }
}

#[test]
fn quarantine_roundtrip_preserves_partial_panics_and_frozen_dispatch() {
    let mut book = QuarantineBook::default();
    let event = EventId(Digest32([1; 32]));
    let mut attempts = 0;
    assert!(matches!(
        book.run_guarded(Symbol::ETH, event, Ts(1), &FaultPlan::default(), || {
            attempts += 1;
            if attempts < 3 {
                std::panic::resume_unwind(Box::new("fault"));
            }
        }),
        Guarded::Ran(())
    ));
    let faults = FaultPlan {
        reducer_panics: [(Symbol::BTC, Ts(2))].into_iter().collect(),
    };
    assert!(matches!(
        book.run_guarded(Symbol::BTC, event, Ts(2), &faults, || ()),
        Guarded::Quarantined(_)
    ));
    let snapshot = book.capture_snapshot();
    let wire = serde_json::to_vec(&snapshot).unwrap();
    let decoded =
        serde_json::from_slice::<crypto_runtime::kernel::quarantine::QuarantineBookSnapshot>(&wire)
            .unwrap();
    let mut restored = decoded.restore_checked(limits()).unwrap();
    assert_eq!(snapshot, restored.capture_snapshot());
    let mut dispatched = false;
    assert!(matches!(
        restored.run_guarded(Symbol::BTC, event, Ts(3), &FaultPlan::default(), || {
            dispatched = true;
        }),
        Guarded::Frozen
    ));
    assert!(!dispatched);
    let mut malformed = snapshot.clone();
    malformed.frozen.clear();
    assert!(malformed.restore_checked(limits()).is_err());
    let mut malformed = snapshot.clone();
    malformed.panics[0].1 = 4;
    assert!(malformed.restore_checked(limits()).is_err());
    let mut malformed = snapshot.clone();
    malformed.panics.push(malformed.panics[0]);
    assert!(malformed.restore_checked(limits()).is_err());
    assert!(
        snapshot
            .restore_checked(SnapshotLimits {
                max_entries: 1,
                ..limits()
            })
            .is_err()
    );
}

fn funnel() -> FunnelLedgerSnapshot {
    FunnelLedgerSnapshot {
        dropped: vec![("scenario:ROOM".into(), 4)],
        created: vec!["a".into(), "b".into()],
        closed: vec!["a".into(), "orphan".into()],
        violations: vec!["card a created twice".into(), "card a created twice".into()],
        stage_reasons: vec![
            (("campaign".into(), "OPENED".into()), 2),
            (("trigger".into(), "WAIT".into()), 0),
        ],
        kinds: vec![("CampaignOpened".into(), 2)],
    }
}

#[test]
fn funnel_preserves_invalid_history_and_all_counters() {
    let snapshot = funnel();
    let wire = serde_json::to_vec(&snapshot).unwrap();
    let decoded: FunnelLedgerSnapshot = serde_json::from_slice(&wire).unwrap();
    let ledger = decoded.restore_checked(limits()).unwrap();
    assert_eq!(snapshot, ledger.capture_snapshot());
    let report = ledger.build_report(Some(1));
    assert!(!report.identity_holds);
    assert_eq!(report.observed_eligible, 6);
    assert_eq!(report.in_progress, 1);
    assert_eq!(report.violations.len(), 3);
}

#[test]
fn funnel_refuses_order_duplicates_limits_and_report_overflow() {
    let mut snapshot = funnel();
    snapshot.created.reverse();
    assert!(snapshot.restore_checked(limits()).is_err());
    let mut snapshot = funnel();
    snapshot
        .stage_reasons
        .push(snapshot.stage_reasons[0].clone());
    assert!(snapshot.restore_checked(limits()).is_err());
    let mut snapshot = funnel();
    snapshot.dropped[0].1 = u64::MAX;
    assert!(snapshot.restore_checked(limits()).is_err());
    assert!(
        funnel()
            .restore_checked(SnapshotLimits {
                max_string_bytes: 1,
                ..limits()
            })
            .is_err()
    );
    assert!(
        funnel()
            .restore_checked(SnapshotLimits {
                max_entries: 1,
                ..limits()
            })
            .is_err()
    );
}
