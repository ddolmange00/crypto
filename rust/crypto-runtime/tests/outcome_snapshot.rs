mod kernel_fixture;

use crypto_domain::ids::{CardId, Revision};
use crypto_domain::level::{EpisodeGeom, EpisodeGeomFields};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{
    RevisionCause, ScenarioCard, ScenarioLifecycle, ScenarioRevision, ScenarioRevisionFields,
    ScenarioRevisionKind,
};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_runtime::replay::outcome::{Outcome, OutcomeTracker};
use crypto_scenario::book::RevisionRecord;
use kernel_fixture::{Fallible, HOUR, MINUTE, SYNTH_START};

fn limits() -> SnapshotLimits {
    SnapshotLimits {
        max_entries: 100,
        max_string_bytes: 4096,
    }
}

fn revision(
    id: u64,
    triggered: bool,
    emergency: f64,
    target: f64,
    ttl: u32,
) -> Fallible<RevisionRecord> {
    let spec = kernel_fixture::LongCampaign {
        entry: 100.0,
        qty: 1_000_000,
        e_rt: emergency,
        s_close: None,
        first_minute: SYNTH_START,
    };
    let geometry = EpisodeGeom::try_from(EpisodeGeomFields {
        lo: kernel_fixture::px(98.0),
        hi: kernel_fixture::px(99.0),
        mid: kernel_fixture::px(98.5),
        eps: kernel_fixture::px(0.1),
        a_f64: 1.0,
    })?;
    let mut card = kernel_fixture::synthetic_card(&spec, geometry)?.into_fields();
    card.card_id = CardId(id);
    card.ttl_bars = ttl;
    card.targets.t1_near = kernel_fixture::px(target);
    card.lifecycle = if triggered {
        ScenarioLifecycle::Triggered
    } else {
        ScenarioLifecycle::Armed
    };
    card.revised_at = Ts(SYNTH_START + if triggered { HOUR } else { 0 });
    let card = ScenarioCard::try_from(card)?;
    Ok(RevisionRecord {
        revision: ScenarioRevision::try_from(ScenarioRevisionFields {
            card_id: card.card_id,
            from: Revision(if triggered { 1 } else { 0 }),
            to: Revision(if triggered { 2 } else { 1 }),
            kind: if triggered {
                ScenarioRevisionKind::Revised
            } else {
                ScenarioRevisionKind::Created
            },
            cause: RevisionCause::MapRevision {
                map_revision: Revision(1),
            },
        })?,
        card,
    })
}

fn restore(tracker: &OutcomeTracker, at: Ts) -> Fallible<OutcomeTracker> {
    let snapshot = tracker.capture_snapshot_checked(at)?;
    let wire = serde_json::to_vec(&snapshot)?;
    let restored = OutcomeTracker::restore_snapshot_checked(
        serde_json::from_slice(&wire)?,
        Symbol::BTC,
        at,
        limits(),
    )?;
    assert_eq!(snapshot, restored.capture_snapshot_checked(at)?);
    Ok(restored)
}

#[test]
fn native_revision_and_minute_continuation_preserves_all_outcomes() -> Fallible<()> {
    let mut tracker = OutcomeTracker::default();
    for (id, emergency, target, ttl) in [
        (1, 90.0, 120.0, 1),
        (9, 98.0, 110.0, 1),
        (2, 90.0, 110.0, 1),
        (3, 90.0, 120.0, 1),
        (4, 90.0, 120.0, 2),
    ] {
        tracker.record_revisions(&[revision(id, false, emergency, target, ttl)?])?;
    }
    tracker = restore(&tracker, Ts(SYNTH_START))?;
    for (id, emergency, target, ttl) in [
        (9, 98.0, 110.0, 1),
        (2, 90.0, 110.0, 1),
        (3, 90.0, 120.0, 1),
        (4, 90.0, 120.0, 2),
    ] {
        tracker.record_revisions(&[revision(id, true, emergency, target, ttl)?])?;
    }
    let trigger = Ts(SYNTH_START + HOUR);
    assert_eq!(
        tracker.capture_snapshot_checked(trigger)?.pending,
        vec![CardId(9), CardId(2), CardId(3), CardId(4)]
    );
    let mut restored = restore(&tracker, trigger)?;
    // Reaches both lines, but opens before the trigger: it must not decide any card.
    let before = kernel_fixture::minute_bar(trigger.0 - MINUTE, 100.0, 130.0, 80.0, 100.0)?;
    for owner in [&mut tracker, &mut restored] {
        owner.apply_minute(&before)?;
    }
    assert_eq!(tracker.capture_snapshot_checked(trigger)?.pending.len(), 4);
    // Card 9 reaches both E and T1: conservative E; card 2 reaches only T1.
    let hit = kernel_fixture::minute_bar(trigger.0, 100.0, 111.0, 97.0, 100.0)?;
    for owner in [&mut tracker, &mut restored] {
        owner.apply_minute(&hit)?;
    }
    let decided = Ts(trigger.0 + MINUTE);
    assert_eq!(
        tracker.capture_snapshot_checked(decided)?,
        restored.capture_snapshot_checked(decided)?
    );
    restored = restore(&restored, decided)?;
    let horizon = Ts(trigger.0 + HOUR);
    let timeout = kernel_fixture::minute_bar(horizon.0, 100.0, 101.0, 99.0, 100.0)?;
    for owner in [&mut tracker, &mut restored] {
        owner.apply_minute(&timeout)?;
    }
    let at = Ts(horizon.0 + MINUTE);
    assert_eq!(
        tracker.capture_snapshot_checked(at)?,
        restored.capture_snapshot_checked(at)?
    );
    restored = restore(&restored, at)?;
    let original = serde_json::to_vec(&tracker.finish(at))?;
    let lines = restored.finish(at);
    assert_eq!(original, serde_json::to_vec(&lines)?);
    let outcome = |id| {
        lines
            .iter()
            .find(|line| line.card_id == format!("{id:016x}"))
            .map(|line| line.outcome)
    };
    assert_eq!(outcome(1), Some(Outcome::NotTriggered));
    assert_eq!(outcome(9), Some(Outcome::E));
    assert_eq!(outcome(2), Some(Outcome::T1));
    assert_eq!(outcome(3), Some(Outcome::Timeout));
    assert_eq!(outcome(4), Some(Outcome::Open));
    Ok(())
}

#[test]
fn malformed_membership_identity_pit_and_horizon_are_rejected() -> Fallible<()> {
    let mut tracker = OutcomeTracker::default();
    tracker.record_revisions(&[revision(9, false, 98.0, 110.0, 1)?])?;
    tracker.record_revisions(&[revision(9, true, 98.0, 110.0, 1)?])?;
    let at = Ts(SYNTH_START + HOUR);
    let snapshot = tracker.capture_snapshot_checked(at)?;
    let mut bad = snapshot.clone();
    bad.pending.clear();
    assert!(OutcomeTracker::restore_snapshot_checked(bad, Symbol::BTC, at, limits()).is_err());
    let mut bad = snapshot.clone();
    bad.pending.push(CardId(9));
    assert!(OutcomeTracker::restore_snapshot_checked(bad, Symbol::BTC, at, limits()).is_err());
    let mut bad = snapshot.clone();
    bad.cards[0].line.schema.push('x');
    assert!(OutcomeTracker::restore_snapshot_checked(bad, Symbol::BTC, at, limits()).is_err());
    let mut bad = snapshot.clone();
    bad.cards[0].line.card_id = "wrong".into();
    assert!(OutcomeTracker::restore_snapshot_checked(bad, Symbol::BTC, at, limits()).is_err());
    let mut bad = snapshot.clone();
    bad.cards[0].trigger.as_mut().ok_or("trigger")?.horizon_end = Ts(i64::MAX);
    assert!(OutcomeTracker::restore_snapshot_checked(bad, Symbol::BTC, at, limits()).is_err());
    let mut bad = snapshot.clone();
    bad.cards[0].line.outcome = Outcome::Timeout;
    bad.cards[0].line.outcome_at_us = bad.cards[0].line.horizon_end_us;
    bad.pending.clear();
    assert!(OutcomeTracker::restore_snapshot_checked(bad, Symbol::BTC, at, limits()).is_err());
    assert!(
        OutcomeTracker::restore_snapshot_checked(snapshot.clone(), Symbol::ETH, at, limits())
            .is_err()
    );
    assert!(
        OutcomeTracker::restore_snapshot_checked(
            snapshot,
            Symbol::BTC,
            at,
            SnapshotLimits {
                max_string_bytes: 1,
                ..limits()
            }
        )
        .is_err()
    );
    Ok(())
}
