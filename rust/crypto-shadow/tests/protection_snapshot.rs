//! Full protection memory survives a checkpoint before the next real evaluation.
#[allow(dead_code)]
mod fixtures;

use std::collections::BTreeMap;

use crypto_domain::ids::{CampaignId, canonical_digest};
use crypto_domain::num::{Qty, Ts};
use crypto_domain::shadow::{MarkSource, ProtectionState, ProtectionStateFields, StopLine};
use crypto_domain::symbol::{Side, Symbol};
use crypto_shadow::costs::ShadowFeeSchedule;
use crypto_shadow::protection::{
    JudgeBasis, MarkBar, MarkMinute, MarkSourceTracker, OfficialMark, ProtectionBook,
    ProtectionBookSnapshot, ProtectionEval, ProtectionInput, ProtectionPolicy,
    ProtectionSnapshotError, ProtectionSnapshotLimits, StopLineAt, StopLineHistory,
    protection_eval,
};
use fixtures::*;

const POLICY: ProtectionPolicy = ProtectionPolicy::INITIAL;
const FEES: ShadowFeeSchedule = ShadowFeeSchedule::INITIAL;
// Explicit fixture budgets, independent of the production protection backlog policy.
const LIMITS: ProtectionSnapshotLimits = ProtectionSnapshotLimits {
    max_pending_minutes: 8,
    max_line_history: 4,
    max_filled_versions: 4,
};

fn mark(ohlc: [i64; 4]) -> MarkBar {
    MarkBar {
        open: px(ohlc[0]),
        high: px(ohlc[1]),
        low: px(ohlc[2]),
        close: px(ohlc[3]),
    }
}

fn empty_minute(minute: i64) -> MarkMinute {
    MarkMinute {
        open_time: at(minute),
        ws: None,
        sampled: None,
        official: None,
        last: None,
    }
}

fn evaluate(
    book: &ProtectionBook,
    state: &ProtectionState,
    marks: &BTreeMap<Ts, MarkMinute>,
    decision_at: Ts,
    history: &[StopLineAt],
    policy: &ProtectionPolicy,
) -> Fallible<ProtectionEval> {
    let inventory_history = BTreeMap::from([(at(0), qty(8))]);
    Ok(protection_eval(
        book,
        &ProtectionInput {
            state,
            line_history: history,
            inventory: qty(8),
            inventory_history: &inventory_history,
            qty_step: Qty(1),
            marks,
            decision_at,
            slip: px(5),
            tick: TICK,
            fees: &FEES,
        },
        policy,
    )?)
}

fn restore(
    snapshot: ProtectionBookSnapshot,
    state: &ProtectionState,
    captured_at: Ts,
    policy: &ProtectionPolicy,
) -> Result<ProtectionBook, ProtectionSnapshotError> {
    ProtectionBook::restore_snapshot_checked(snapshot, state, &[], captured_at, policy, LIMITS)
}

#[test]
fn provisional_official_recheck_and_filled_idempotency_survive_restore() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let sampled = MarkMinute {
        sampled: Some(mark([9_900, 9_910, 9_810, 9_820])),
        ..empty_minute(0)
    };
    let first = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &state,
        &BTreeMap::from([(at(0), sampled)]),
        at(1),
        &[],
        &POLICY,
    )?;
    assert_eq!(first.fill, None);
    let snapshot = first.book.capture_snapshot(at(1), LIMITS)?;
    assert_eq!(
        snapshot.pending[0].provisional,
        Some(JudgeBasis::MarkSampled)
    );
    let restored = restore(snapshot.clone(), &state, at(1), &POLICY)?;
    assert_eq!(restored, first.book);
    assert_eq!(
        canonical_digest("protection snapshot fixture", &snapshot)?,
        canonical_digest(
            "protection snapshot fixture",
            &restored.capture_snapshot(at(1), LIMITS)?
        )?
    );

    let official = MarkMinute {
        official: Some(OfficialMark {
            bar: mark([9_900, 9_910, 9_780, 9_800]),
            received_at: Ts(at(1).0 + 30_000_000),
        }),
        ..sampled
    };
    let marks = BTreeMap::from([(at(0), official)]);
    let expected = evaluate(&first.book, &state, &marks, at(2), &[], &POLICY)?;
    let actual = evaluate(&restored, &state, &marks, at(2), &[], &POLICY)?;
    assert_eq!(actual, expected);
    let fill = actual
        .fill
        .ok_or("official correction must fill the previously missed breach")?;
    assert_eq!(
        (fill.basis, fill.fill.late, fill.fill.filled_at),
        (JudgeBasis::MarkOfficial, true, at(1))
    );
    assert_eq!((fill.fill.px, fill.fill.qty), (px(9_795), qty(8)));
    let filled = actual.book.capture_snapshot(at(2), LIMITS)?;
    assert_eq!(filled.filled_versions, vec![1]);
    let no_filled = ProtectionSnapshotLimits {
        max_filled_versions: 0,
        ..LIMITS
    };
    assert!(actual.book.capture_snapshot(at(2), no_filled).is_err());
    assert!(
        ProtectionBook::restore_snapshot_checked(
            filled.clone(),
            &state,
            &[],
            at(2),
            &POLICY,
            no_filled
        )
        .is_err()
    );
    let resumed = restore(filled.clone(), &state, at(2), &POLICY)?;
    let later = BTreeMap::from([(
        at(1),
        MarkMinute {
            ws: Some(mark([9_900, 9_910, 9_780, 9_800])),
            ..empty_minute(1)
        },
    )]);
    let expected = evaluate(&actual.book, &state, &later, at(3), &[], &POLICY)?;
    let next = evaluate(&resumed, &state, &later, at(3), &[], &POLICY)?;
    assert_eq!(next, expected);
    assert_eq!(
        next.fill, None,
        "a restored filled version cannot stop the same inventory twice"
    );

    let mut duplicate = filled.clone();
    duplicate.filled_versions.push(1);
    assert!(restore(duplicate, &state, at(2), &POLICY).is_err());
    let mut unknown = filled;
    unknown.filled_versions[0] = 2;
    assert!(restore(unknown, &state, at(2), &POLICY).is_err());
    Ok(())
}

#[test]
fn unavailable_backlog_eviction_cursor_and_alert_memory_survive_restore() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let policy = ProtectionPolicy {
        max_backlog_minutes: 2,
        ..POLICY
    };
    let first = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &state,
        &BTreeMap::new(),
        at(5),
        &[],
        &policy,
    )?;
    let snapshot = first.book.capture_snapshot(at(5), LIMITS)?;
    assert_eq!(
        (
            snapshot.next_minute,
            snapshot.evicted_minutes,
            snapshot.judged_through
        ),
        (at(5), 3, None)
    );
    assert_eq!(
        snapshot
            .pending
            .iter()
            .map(|minute| (minute.open_time, minute.unavailable_reported))
            .collect::<Vec<_>>(),
        vec![(at(3), true), (at(4), false)]
    );
    let restored = restore(snapshot.clone(), &state, at(5), &policy)?;
    assert_eq!(restored, first.book);
    let recovered = BTreeMap::from([(
        at(4),
        MarkMinute {
            official: Some(OfficialMark {
                bar: mark([9_900, 9_910, 9_780, 9_800]),
                received_at: at(6),
            }),
            ..empty_minute(4)
        },
    )]);
    let expected = evaluate(&first.book, &state, &recovered, at(6), &[], &policy)?;
    let actual = evaluate(&restored, &state, &recovered, at(6), &[], &policy)?;
    assert_eq!(actual, expected);
    let fill = actual
        .fill
        .ok_or("the recovered retained minute must breach")?;
    assert_eq!(
        (fill.minute_open, fill.fill.filled_at, fill.fill.late),
        (at(4), at(5), true)
    );
    assert_eq!(
        actual
            .evicted
            .ok_or("registration must evict minute 3")?
            .first_open,
        at(3)
    );
    assert!(actual.unavailable.is_empty());

    let waiting = evaluate(&restored, &state, &BTreeMap::new(), at(5), &[], &policy)?;
    assert!(
        waiting.unavailable.is_empty(),
        "previously reported outage must not alert twice"
    );
    let mut lost = snapshot;
    lost.pending.remove(0);
    assert!(
        restore(lost, &state, at(5), &policy).is_err(),
        "an unjudged minute cannot disappear without a corresponding eviction"
    );
    Ok(())
}

#[test]
fn restored_backlog_uses_the_historical_line_before_rearm() -> TestResult {
    let v1 = protection_state(Side::Long, px(9_800))?;
    let v2_line = StopLine {
        px: px(9_700),
        version: 2,
    };
    let v2 = ProtectionState::try_from(ProtectionStateFields {
        realtime_stop: v2_line,
        ..v1.into_fields()
    })?;
    let history = [StopLineAt {
        effective_from: at(2),
        line: v2_line,
    }];
    let first = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), v1.realtime_stop)?,
        &v2,
        &BTreeMap::new(),
        at(2),
        &history,
        &POLICY,
    )?;
    let snapshot = first.book.capture_snapshot(at(2), LIMITS)?;
    assert_eq!(snapshot.lines.entries.len(), 2);
    let restored = restore(snapshot.clone(), &v2, at(2), &POLICY)?;
    let recovered = BTreeMap::from([(
        at(0),
        MarkMinute {
            ws: Some(mark([9_850, 9_860, 9_750, 9_780])),
            ..empty_minute(0)
        },
    )]);
    let expected = evaluate(&first.book, &v2, &recovered, at(3), &[], &POLICY)?;
    let actual = evaluate(&restored, &v2, &recovered, at(3), &[], &POLICY)?;
    assert_eq!(actual, expected);
    let fill = actual
        .fill
        .ok_or("the historical 98.00 line must breach, unlike the later 97.00 line")?;
    assert_eq!(
        (fill.stop.version, fill.fill.px, fill.minute_open),
        (1, px(9_795), at(0))
    );
    assert!(
        restore(snapshot, &v1, at(2), &POLICY).is_err(),
        "restoration must bind the latest line to the owning campaign state"
    );
    Ok(())
}

#[test]
fn historical_residual_rearm_preserves_the_unmerged_book_until_next_evaluation() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let old_breach = BTreeMap::from([(
        at(0),
        MarkMinute {
            ws: Some(mark([9_900, 9_910, 9_780, 9_800])),
            ..empty_minute(0)
        },
    )]);
    let inventory_history = BTreeMap::from([(at(1), qty(3)), (at(3), qty(8))]);
    let first = protection_eval(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &ProtectionInput {
            state: &state,
            line_history: &[],
            inventory: qty(8),
            inventory_history: &inventory_history,
            qty_step: Qty(1),
            marks: &old_breach,
            decision_at: at(4),
            slip: px(5),
            tick: TICK,
            fees: &FEES,
        },
        &POLICY,
    )?;
    assert_eq!(
        first
            .fill
            .ok_or("the historical three units must stop")?
            .fill
            .qty,
        qty(3)
    );
    // Runtime reports the residual inventory's next-version line after this evaluation.
    let rearmed = ProtectionState::try_from(ProtectionStateFields {
        realtime_stop: StopLine {
            px: state.realtime_stop.px,
            version: 2,
        },
        ..state.into_fields()
    })?;
    let deferred = [StopLineAt {
        effective_from: at(5),
        line: rearmed.realtime_stop,
    }];
    let snapshot = first.book.capture_snapshot(at(4), LIMITS)?;
    assert_eq!(snapshot.lines.entries.len(), 1);
    assert_eq!(snapshot.filled_versions, vec![1]);
    assert!(
        restore(snapshot.clone(), &rearmed, at(4), &POLICY).is_err(),
        "a state-ahead line requires its separately captured reported history"
    );
    let restored = ProtectionBook::restore_snapshot_checked(
        snapshot.clone(),
        &rearmed,
        &deferred,
        at(4),
        &POLICY,
        LIMITS,
    )?;
    assert_eq!(
        restored, first.book,
        "restoration must not merge a deferred line or advance the book"
    );
    assert_eq!(restored.capture_snapshot(at(4), LIMITS)?, snapshot);
    let remaining = BTreeMap::from([(at(3), qty(5))]);
    let marks: BTreeMap<_, _> = (1..=4)
        .map(|minute| {
            (
                at(minute),
                MarkMinute {
                    ws: Some(mark(if minute == 4 {
                        [9_900, 9_910, 9_780, 9_800]
                    } else {
                        [9_900, 9_920, 9_880, 9_900]
                    })),
                    ..empty_minute(minute)
                },
            )
        })
        .collect();
    let input = ProtectionInput {
        state: &rearmed,
        line_history: &deferred,
        inventory: qty(5),
        inventory_history: &remaining,
        qty_step: Qty(1),
        marks: &marks,
        decision_at: at(5),
        slip: px(5),
        tick: TICK,
        fees: &FEES,
    };
    let expected = protection_eval(&first.book, &input, &POLICY)?;
    let actual = protection_eval(&restored, &input, &POLICY)?;
    assert_eq!(actual, expected);
    let fill = actual
        .fill
        .ok_or("the next-boundary version must protect the remaining five units")?;
    assert_eq!(
        (fill.stop.version, fill.fill.qty, fill.fill.filled_at),
        (2, qty(5), at(5))
    );

    let mut too_future = deferred;
    too_future[0].effective_from = at(6);
    assert!(
        ProtectionBook::restore_snapshot_checked(
            snapshot.clone(),
            &rearmed,
            &too_future,
            at(4),
            &POLICY,
            LIMITS
        )
        .is_err()
    );
    let mut rewritten = deferred;
    rewritten[0].effective_from = at(1);
    assert!(
        ProtectionBook::restore_snapshot_checked(
            snapshot.clone(),
            &rearmed,
            &rewritten,
            at(4),
            &POLICY,
            LIMITS
        )
        .is_err()
    );
    let duplicated = [deferred[0], deferred[0]];
    assert!(
        ProtectionBook::restore_snapshot_checked(
            snapshot.clone(),
            &rearmed,
            &duplicated,
            at(4),
            &POLICY,
            LIMITS
        )
        .is_err()
    );
    let conflicting = [
        StopLineAt {
            effective_from: at(0),
            line: StopLine {
                px: px(9_799),
                version: 1,
            },
        },
        deferred[0],
    ];
    assert!(
        ProtectionBook::restore_snapshot_checked(
            snapshot.clone(),
            &rearmed,
            &conflicting,
            at(4),
            &POLICY,
            LIMITS
        )
        .is_err()
    );
    let mut contaminated = snapshot;
    contaminated
        .lines
        .entries
        .push(crypto_shadow::protection::StopLineAtSnapshot {
            effective_from: at(5),
            line: rearmed.realtime_stop,
        });
    assert!(
        ProtectionBook::restore_snapshot_checked(
            contaminated,
            &rearmed,
            &deferred,
            at(4),
            &POLICY,
            LIMITS
        )
        .is_err(),
        "future reported lines cannot be smuggled into the internal PIT history"
    );
    Ok(())
}

#[test]
fn malformed_book_identity_cursors_and_pending_state_are_refused() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let first = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &state,
        &BTreeMap::new(),
        at(2),
        &[],
        &POLICY,
    )?;
    let source = first.book.capture_snapshot(at(2), LIMITS)?;
    let mut cases = Vec::new();
    let mut bad = source.clone();
    bad.campaign_id = CampaignId(2);
    cases.push(("campaign", bad));
    let mut bad = source.clone();
    bad.schema.push('x');
    cases.push(("schema", bad));
    let mut bad = source.clone();
    bad.captured_at = at(3);
    cases.push(("capture", bad));
    let mut bad = source.clone();
    bad.lines.captured_at = at(1);
    cases.push(("nested capture", bad));
    let mut bad = source.clone();
    bad.next_minute = Ts(at(2).0 + 1);
    cases.push(("off-grid", bad));
    let mut bad = source.clone();
    bad.next_minute = at(3);
    cases.push(("future cursor", bad));
    let mut bad = source.clone();
    bad.judged_through = Some(at(3));
    cases.push(("future judgement", bad));
    let mut bad = source.clone();
    bad.pending.push(bad.pending[1].clone());
    cases.push(("duplicate minute", bad));
    let mut bad = source.clone();
    bad.pending.reverse();
    cases.push(("reordered minutes", bad));
    let mut bad = source.clone();
    bad.pending[0].provisional = Some(JudgeBasis::MarkOfficial);
    bad.judged_through = Some(at(1));
    cases.push(("official provisional", bad));
    let mut bad = source.clone();
    bad.pending[0].provisional = Some(JudgeBasis::MarkWs);
    cases.push(("provisional without judgement", bad));
    let mut bad = source.clone();
    bad.pending[1].unavailable_reported = true;
    cases.push(("early outage report", bad));
    let mut bad = source.clone();
    bad.filled_versions.push(1);
    cases.push(("unjudged fill", bad));
    let mut bad = source;
    bad.evicted_minutes = u64::MAX;
    cases.push(("eviction overflow", bad));
    for (case, snapshot) in cases {
        assert!(
            restore(snapshot, &state, at(2), &POLICY).is_err(),
            "accepted malformed {case}"
        );
    }
    Ok(())
}

#[test]
fn snapshot_collection_budgets_are_checked_on_capture_and_restore() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let first = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &state,
        &BTreeMap::new(),
        at(2),
        &[],
        &POLICY,
    )?;
    let snapshot = first.book.capture_snapshot(at(2), LIMITS)?;
    let low = ProtectionSnapshotLimits {
        max_pending_minutes: 1,
        ..LIMITS
    };
    assert!(matches!(
        first.book.capture_snapshot(at(2), low),
        Err(ProtectionSnapshotError::Capacity {
            section: "pending minutes",
            ..
        })
    ));
    assert!(matches!(
        ProtectionBook::restore_snapshot_checked(
            snapshot.clone(),
            &state,
            &[],
            at(2),
            &POLICY,
            low
        ),
        Err(ProtectionSnapshotError::Capacity {
            section: "pending minutes",
            ..
        })
    ));
    let low = ProtectionSnapshotLimits {
        max_line_history: 0,
        ..LIMITS
    };
    assert!(first.book.capture_snapshot(at(2), low).is_err());
    assert!(
        ProtectionBook::restore_snapshot_checked(snapshot, &state, &[], at(2), &POLICY, low)
            .is_err()
    );
    Ok(())
}

#[test]
fn line_history_retains_coincident_effective_times_and_rejects_malformed_entries() -> TestResult {
    let line = StopLine {
        px: px(9_800),
        version: 1,
    };
    let mut history = StopLineHistory::new(StopLineAt {
        effective_from: at(0),
        line,
    });
    history.merge(
        &[StopLineAt {
            effective_from: at(0),
            line: StopLine {
                px: px(9_850),
                version: 2,
            },
        }],
        None,
        at(0),
    )?;
    let snapshot = history.capture_snapshot(at(0), LIMITS.max_line_history)?;
    let restored = StopLineHistory::restore_snapshot_checked(
        snapshot.clone(),
        at(0),
        LIMITS.max_line_history,
    )?;
    assert_eq!(restored, history);
    assert_eq!(
        restored.line_at(at(0)),
        Some(StopLine {
            px: px(9_850),
            version: 2
        })
    );
    let mut duplicate = snapshot.clone();
    duplicate.entries[1].line.version = 1;
    assert!(
        StopLineHistory::restore_snapshot_checked(duplicate, at(0), LIMITS.max_line_history)
            .is_err()
    );
    let mut reversed = snapshot.clone();
    reversed.entries.reverse();
    assert!(
        StopLineHistory::restore_snapshot_checked(reversed, at(0), LIMITS.max_line_history)
            .is_err()
    );
    let mut future = snapshot.clone();
    future.entries[1].effective_from = at(1);
    assert!(
        StopLineHistory::restore_snapshot_checked(future, at(0), LIMITS.max_line_history).is_err()
    );
    let mut empty = snapshot;
    empty.entries.clear();
    assert!(
        StopLineHistory::restore_snapshot_checked(empty, at(0), LIMITS.max_line_history).is_err()
    );
    assert!(history.capture_snapshot(at(0), 1).is_err());
    Ok(())
}

#[test]
fn a_superseded_version_that_protected_no_minute_cannot_authorize_a_fill() -> TestResult {
    let v1 = protection_state(Side::Long, px(9_800))?;
    let v2 = ProtectionState::try_from(ProtectionStateFields {
        realtime_stop: StopLine {
            px: px(9_850),
            version: 2,
        },
        ..v1.into_fields()
    })?;
    let history = [StopLineAt {
        effective_from: at(0),
        line: v2.realtime_stop,
    }];
    let quiet = BTreeMap::from([(
        at(0),
        MarkMinute {
            official: Some(OfficialMark {
                bar: mark([9_900, 9_920, 9_880, 9_900]),
                received_at: at(1),
            }),
            ..empty_minute(0)
        },
    )]);
    let first = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), v1.realtime_stop)?,
        &v2,
        &quiet,
        at(1),
        &history,
        &POLICY,
    )?;
    let mut snapshot = first.book.capture_snapshot(at(1), LIMITS)?;
    assert_eq!(restore(snapshot.clone(), &v2, at(1), &POLICY)?, first.book);
    snapshot.filled_versions.push(1);
    assert!(
        restore(snapshot, &v2, at(1), &POLICY).is_err(),
        "version 1 was superseded before any protected minute closed"
    );
    Ok(())
}

#[test]
fn source_hysteresis_candidate_survives_restore_and_malformed_candidates_fail() -> TestResult {
    let (recorded, _) = MarkSourceTracker::default().update(
        Symbol::BTC,
        Some(MarkSource::MarkWs),
        at(0),
        &POLICY,
    )?;
    let (candidate, change) =
        recorded.update(Symbol::BTC, Some(MarkSource::MarkSampled), at(1), &POLICY)?;
    assert_eq!(change, None);
    let cut = Ts(at(1).0 + 30_000_000);
    let snapshot = candidate.capture_snapshot(cut)?;
    let restored = MarkSourceTracker::restore_snapshot_checked(snapshot.clone(), cut)?;
    assert_eq!(restored, candidate);
    let expected = candidate.update(Symbol::BTC, Some(MarkSource::MarkSampled), at(2), &POLICY)?;
    let actual = restored.update(Symbol::BTC, Some(MarkSource::MarkSampled), at(2), &POLICY)?;
    assert_eq!(actual, expected);
    let transition = actual
        .1
        .ok_or("the restored candidate must complete its hysteresis")?;
    assert_eq!(
        (transition.from, transition.to, transition.at),
        (Some(MarkSource::MarkWs), MarkSource::MarkSampled, at(2))
    );
    let mut orphan = snapshot.clone();
    orphan.recorded = None;
    assert!(MarkSourceTracker::restore_snapshot_checked(orphan, cut).is_err());
    let mut same = snapshot.clone();
    same.recorded = Some(MarkSource::MarkSampled);
    assert!(MarkSourceTracker::restore_snapshot_checked(same, cut).is_err());
    let mut future = snapshot;
    future.candidate.as_mut().ok_or("fixture candidate")?.since = at(2);
    assert!(MarkSourceTracker::restore_snapshot_checked(future, cut).is_err());
    Ok(())
}

fn refuses_unknown_field<T: for<'de> serde::Deserialize<'de>>() -> TestResult {
    let fields = [("unexpected_checkpoint_field", 0i64)];
    let input =
        serde::de::value::MapDeserializer::<_, serde::de::value::Error>::new(fields.into_iter());
    let error = T::deserialize(input)
        .err()
        .ok_or("snapshot accepted an unknown field")?;
    assert!(
        error.to_string().contains("unknown field"),
        "wrong refusal: {error}"
    );
    Ok(())
}

#[test]
fn every_snapshot_object_rejects_unknown_wire_fields() -> TestResult {
    use crypto_shadow::protection::{
        MarkSourceCandidateSnapshot, MarkSourceTrackerSnapshot, PendingMinuteSnapshot,
        StopLineAtSnapshot, StopLineHistorySnapshot,
    };
    refuses_unknown_field::<ProtectionBookSnapshot>()?;
    refuses_unknown_field::<PendingMinuteSnapshot>()?;
    refuses_unknown_field::<StopLineHistorySnapshot>()?;
    refuses_unknown_field::<StopLineAtSnapshot>()?;
    refuses_unknown_field::<MarkSourceTrackerSnapshot>()?;
    refuses_unknown_field::<MarkSourceCandidateSnapshot>()?;
    Ok(())
}
