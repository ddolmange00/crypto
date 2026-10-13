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
        daily_opened: vec![],
        daily_cards: vec![],
        daily_blocks: vec![],
    }
}

/// D-67: KST day indexes 20_700 (2026-09-04) … 20_702.
fn funnel_with_days() -> FunnelLedgerSnapshot {
    FunnelLedgerSnapshot {
        daily_opened: vec![(20_700, 3), (20_701, 20), (20_702, 1)],
        daily_cards: vec![(20_700, 9), (20_701, 40), (20_702, 2)],
        daily_blocks: vec![(
            20_700,
            vec![
                ("approval:SYMBOL_SIDE_OPEN".into(), 4),
                ("package_entry:SCORE_EXPECTED_R_BELOW".into(), 11),
                ("scenario:ROOM_FAIL".into(), 7),
            ],
        )],
        ..funnel()
    }
}

#[test]
fn d67_daily_rows_flag_complete_days_below_target_with_largest_blocks() {
    let snapshot = funnel_with_days();
    let wire = serde_json::to_vec(&snapshot).unwrap();
    let decoded: FunnelLedgerSnapshot = serde_json::from_slice(&wire).unwrap();
    let ledger = decoded.restore_checked(limits()).unwrap();
    assert_eq!(snapshot, ledger.capture_snapshot());
    let report = ledger.build_report(None);
    assert_eq!(report.daily_entry_target_min, 15);
    assert_eq!(report.daily.len(), 3);
    let first = &report.daily[0];
    assert_eq!(first.day, "2026-09-04");
    assert_eq!((first.entries, first.cards_created), (3, 9));
    assert!(first.complete && first.below_target);
    assert_eq!(
        first.top_blocks,
        vec![
            ("package_entry:SCORE_EXPECTED_R_BELOW".to_string(), 11),
            ("scenario:ROOM_FAIL".to_string(), 7),
            ("approval:SYMBOL_SIDE_OPEN".to_string(), 4),
        ]
    );
    assert!(!report.daily[1].below_target);
    // The last day is still open: below target but not counted.
    assert!(!report.daily[2].complete && report.daily[2].below_target);
    assert_eq!(report.days_below_target, 1);
}

#[test]
fn d67_snapshot_without_daily_fields_decodes_and_unordered_days_refuse() {
    let mut wire = serde_json::to_value(funnel()).unwrap();
    let object = wire.as_object_mut().unwrap();
    object.remove("daily_opened");
    object.remove("daily_cards");
    object.remove("daily_blocks");
    let decoded: FunnelLedgerSnapshot = serde_json::from_value(wire).unwrap();
    assert_eq!(decoded, funnel());
    let mut snapshot = funnel_with_days();
    snapshot.daily_opened.reverse();
    assert!(snapshot.restore_checked(limits()).is_err());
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
