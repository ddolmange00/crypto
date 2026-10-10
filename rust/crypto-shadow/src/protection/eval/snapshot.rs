//! Full protection memory; validation precedes every Vec-to-ordered-container restoration.
use super::{PendingMinute, ProtectionBook};
use crate::protection::lines::{StopLineAt, StopLineHistory};
use crate::protection::mark::{JudgeBasis, ProtectionPolicy};
use crate::protection::snapshot::{
    PROTECTION_BOOK_SNAPSHOT_SCHEMA, PendingMinuteSnapshot, ProtectionBookSnapshot,
    ProtectionSnapshotError, ProtectionSnapshotLimits, StopLineAtSnapshot, check_bound, require,
};
use crypto_domain::num::{Dur, Ts};
use crypto_domain::shadow::ProtectionState;

impl ProtectionBook {
    pub fn capture_snapshot(
        &self,
        captured_at: Ts,
        limits: ProtectionSnapshotLimits,
    ) -> Result<ProtectionBookSnapshot, ProtectionSnapshotError> {
        check_bound(
            "pending minutes",
            self.pending.len(),
            limits.max_pending_minutes,
        )?;
        check_bound(
            "filled versions",
            self.filled_versions.len(),
            limits.max_filled_versions,
        )?;
        Ok(ProtectionBookSnapshot {
            schema: PROTECTION_BOOK_SNAPSHOT_SCHEMA.into(),
            captured_at,
            campaign_id: self.campaign_id,
            next_minute: self.next_minute,
            pending: self
                .pending
                .iter()
                .map(|(open, pending)| PendingMinuteSnapshot {
                    open_time: *open,
                    provisional: pending.provisional,
                    unavailable_reported: pending.unavailable_reported,
                })
                .collect(),
            filled_versions: self.filled_versions.iter().copied().collect(),
            lines: self
                .lines
                .capture_snapshot(captured_at, limits.max_line_history)?,
            judged_through: self.judged_through,
            evicted_minutes: self.evicted_minutes,
            quote_fills: self
                .quote_fills
                .iter()
                .map(|(version, at)| (*version, *at))
                .collect(),
        })
    }

    /// `reported_lines` belongs to the caller's separately captured campaign state. A residual
    /// re-arm can be reported after evaluation for the next boundary; it remains unmerged here.
    pub fn restore_snapshot_checked(
        snapshot: ProtectionBookSnapshot,
        state: &ProtectionState,
        reported_lines: &[StopLineAt],
        captured_at: Ts,
        policy: &ProtectionPolicy,
        limits: ProtectionSnapshotLimits,
    ) -> Result<Self, ProtectionSnapshotError> {
        validate_book(
            &snapshot,
            state,
            reported_lines,
            captured_at,
            policy,
            limits,
        )?;
        let lines = StopLineHistory::restore_snapshot_checked(
            snapshot.lines,
            captured_at,
            limits.max_line_history,
        )?;
        Ok(Self {
            campaign_id: snapshot.campaign_id,
            next_minute: snapshot.next_minute,
            pending: snapshot
                .pending
                .into_iter()
                .map(|pending| {
                    (
                        pending.open_time,
                        PendingMinute {
                            provisional: pending.provisional,
                            unavailable_reported: pending.unavailable_reported,
                        },
                    )
                })
                .collect(),
            filled_versions: snapshot.filled_versions.into_iter().collect(),
            lines,
            judged_through: snapshot.judged_through,
            evicted_minutes: snapshot.evicted_minutes,
            quote_fills: snapshot.quote_fills.into_iter().collect(),
        })
    }
}

fn on_grid(at: Ts) -> bool {
    at.0.rem_euclid(Dur::MINUTE.0) == 0
}

fn validate_book(
    snapshot: &ProtectionBookSnapshot,
    state: &ProtectionState,
    reported_lines: &[StopLineAt],
    captured_at: Ts,
    policy: &ProtectionPolicy,
    limits: ProtectionSnapshotLimits,
) -> Result<(), ProtectionSnapshotError> {
    check_bound(
        "pending minutes",
        snapshot.pending.len(),
        limits.max_pending_minutes,
    )?;
    check_bound(
        "filled versions",
        snapshot.filled_versions.len(),
        limits.max_filled_versions,
    )?;
    check_bound(
        "line history",
        snapshot.lines.entries.len(),
        limits.max_line_history,
    )?;
    check_bound(
        "quote fills",
        snapshot.quote_fills.len(),
        limits.max_filled_versions,
    )?;
    require(
        snapshot.schema == PROTECTION_BOOK_SNAPSHOT_SCHEMA
            && snapshot.captured_at == captured_at
            && snapshot.campaign_id == state.campaign_id,
        "book schema/capture/campaign identity mismatch",
    )?;
    require(
        policy.late_window.0 >= 0 && policy.source_hysteresis.0 >= 0,
        "negative protection policy duration",
    )?;
    // Check history before any map/set restoration. Its exact entries must survive intact.
    StopLineHistory::validate_snapshot(&snapshot.lines, captured_at, limits.max_line_history)?;
    let lines = &snapshot.lines.entries;
    validate_reported_lines(
        lines,
        state,
        reported_lines,
        snapshot.judged_through,
        captured_at,
        limits.max_line_history,
    )?;
    let first = lines[0].effective_from;
    require(
        on_grid(first)
            && on_grid(snapshot.next_minute)
            && first <= snapshot.next_minute
            && snapshot.next_minute <= captured_at,
        "book registration minute is off-grid, future or precedes its initial line",
    )?;
    if let Some(judged) = snapshot.judged_through {
        require(
            on_grid(judged)
                && judged >= first.checked_add(Dur::MINUTE)?
                && judged <= snapshot.next_minute,
            "judged watermark is outside registered minutes",
        )?;
    }
    validate_pending(snapshot, lines, captured_at, policy)?;
    validate_filled(snapshot, lines)?;
    validate_minute_accounting(snapshot, first)
}

fn validate_minute_accounting(
    snapshot: &ProtectionBookSnapshot,
    first: Ts,
) -> Result<(), ProtectionSnapshotError> {
    let registered =
        u64::try_from(snapshot.next_minute.duration_since(first)?.0 / Dur::MINUTE.0)
            .map_err(|_| ProtectionSnapshotError::Invariant("negative registered minute count"))?;
    let pending = u64::try_from(snapshot.pending.len())
        .map_err(|_| ProtectionSnapshotError::Invariant("pending minute count overflow"))?;
    let accounted =
        snapshot
            .evicted_minutes
            .checked_add(pending)
            .ok_or(ProtectionSnapshotError::Invariant(
                "evicted/pending count overflow",
            ))?;
    require(
        accounted <= registered,
        "evicted/pending counts exceed registered minutes",
    )?;
    let filled = u64::try_from(snapshot.filled_versions.len() - snapshot.quote_fills.len())
        .map_err(|_| ProtectionSnapshotError::Invariant("filled version count overflow"))?;
    require(
        filled <= registered - accounted,
        "filled versions exceed finalized minutes",
    )?;
    let unjudged = u64::try_from(
        snapshot
            .pending
            .iter()
            .filter(|minute| minute.provisional.is_none())
            .count(),
    )
    .map_err(|_| ProtectionSnapshotError::Invariant("unjudged minute count overflow"))?;
    let unjudged_span = match snapshot.judged_through {
        Some(judged) => {
            u64::try_from(snapshot.next_minute.duration_since(judged)?.0 / Dur::MINUTE.0)
                .map_err(|_| ProtectionSnapshotError::Invariant("negative unjudged minute span"))?
        }
        None => {
            require(
                accounted == registered,
                "minutes disappeared before any judgement",
            )?;
            registered
        }
    };
    require(
        unjudged_span.saturating_sub(unjudged) <= snapshot.evicted_minutes,
        "missing unjudged minutes are not covered by the eviction count",
    )
}

fn validate_reported_lines(
    lines: &[StopLineAtSnapshot],
    state: &ProtectionState,
    reported: &[StopLineAt],
    judged_through: Option<Ts>,
    captured_at: Ts,
    max_entries: usize,
) -> Result<(), ProtectionSnapshotError> {
    check_bound("reported line history", reported.len(), max_entries)?;
    require(
        reported.windows(2).all(|pair| {
            pair[0].line.version < pair[1].line.version
                && pair[0].effective_from <= pair[1].effective_from
        }),
        "reported line history is duplicated or out of order",
    )?;
    let current = lines[lines.len() - 1];
    let mut latest = current;
    let mut new_entries = 0usize;
    for entry in reported {
        if entry.line.version <= current.line.version {
            let known = lines
                .binary_search_by_key(&entry.line.version, |line| line.line.version)
                .ok()
                .map(|index| lines[index]);
            require(
                known.is_some_and(|known| {
                    known.line == entry.line && known.effective_from == entry.effective_from
                }),
                "reported historical line is unknown or conflicts with the book",
            )?;
        } else {
            require(
                entry.line.px.0 > 0
                    && entry.effective_from >= latest.effective_from
                    && entry.effective_from <= captured_at.checked_add(Dur::MINUTE)?
                    && judged_through.is_none_or(|judged| entry.effective_from > judged),
                "reported new line is invalid, rewrites a judgement or exceeds the next boundary",
            )?;
            latest = StopLineAtSnapshot {
                effective_from: entry.effective_from,
                line: entry.line,
            };
            new_entries += 1;
        }
    }
    let merged_count =
        lines
            .len()
            .checked_add(new_entries)
            .ok_or(ProtectionSnapshotError::Invariant(
                "reported line count overflow",
            ))?;
    check_bound("book plus reported line history", merged_count, max_entries)?;
    require(
        latest.line == state.realtime_stop,
        "book plus reported latest line differs from protection state",
    )
}

fn validate_pending(
    snapshot: &ProtectionBookSnapshot,
    lines: &[StopLineAtSnapshot],
    captured_at: Ts,
    policy: &ProtectionPolicy,
) -> Result<(), ProtectionSnapshotError> {
    require(
        snapshot
            .pending
            .windows(2)
            .all(|pair| pair[0].open_time < pair[1].open_time),
        "pending minute keys are duplicated or out of order",
    )?;
    let first = lines[0].effective_from;
    let mut previous_unjudged = None;
    let mut unjudged = 0usize;
    for minute in &snapshot.pending {
        let close = minute.open_time.checked_add(Dur::MINUTE)?;
        require(
            on_grid(minute.open_time)
                && first <= minute.open_time
                && minute.open_time < snapshot.next_minute
                && close <= captured_at,
            "pending minute is outside the registered/PIT line history",
        )?;
        if minute.unavailable_reported {
            require(
                close.checked_add(policy.late_window)? <= captured_at,
                "unavailable minute was reported before its deadline",
            )?;
        }
        if let Some(basis) = minute.provisional {
            require(
                basis != JudgeBasis::MarkOfficial
                    && previous_unjudged.is_none()
                    && snapshot
                        .judged_through
                        .is_some_and(|judged| close <= judged),
                "provisional minute has an invalid basis or lies beyond the judged watermark",
            )?;
        } else {
            require(
                snapshot.judged_through.is_none_or(|judged| close > judged),
                "unjudged minute precedes the judged watermark",
            )?;
            if let Some(previous) = previous_unjudged {
                require(
                    minute.open_time == Ts(previous).checked_add(Dur::MINUTE)?,
                    "unjudged minute tail is not contiguous",
                )?;
            }
            previous_unjudged = Some(minute.open_time.0);
            unjudged += 1;
        }
    }
    if let Some(last) = previous_unjudged {
        require(
            Ts(last).checked_add(Dur::MINUTE)? == snapshot.next_minute,
            "unjudged minute tail does not reach the registration cursor",
        )?;
    }
    require(
        unjudged <= policy.max_backlog_minutes as usize,
        "unjudged minute count exceeds protection backlog policy",
    )
}

fn validate_filled(
    snapshot: &ProtectionBookSnapshot,
    lines: &[StopLineAtSnapshot],
) -> Result<(), ProtectionSnapshotError> {
    require(
        snapshot
            .quote_fills
            .windows(2)
            .all(|pair| pair[0].0 < pair[1].0),
        "quote stop versions are duplicated or out of order",
    )?;
    for (version, receipt) in &snapshot.quote_fills {
        require(
            snapshot.filled_versions.binary_search(version).is_ok()
                && *receipt <= snapshot.captured_at,
            "quote receipt is future or has no filled stop version",
        )?;
    }
    require(
        snapshot
            .filled_versions
            .windows(2)
            .all(|pair| pair[0] < pair[1]),
        "filled stop versions are duplicated or out of order",
    )?;
    for version in &snapshot.filled_versions {
        let index = lines
            .binary_search_by_key(version, |entry| entry.line.version)
            .map_err(|_| ProtectionSnapshotError::Invariant("filled stop version is unknown"))?;
        let effective = lines[index].effective_from;
        if let Ok(quote) = snapshot
            .quote_fills
            .binary_search_by_key(version, |entry| entry.0)
        {
            let receipt = snapshot.quote_fills[quote].1;
            require(
                effective <= receipt
                    && lines
                        .get(index + 1)
                        .is_none_or(|next| receipt < next.effective_from),
                "quote fill did not use the stop effective at its receipt",
            )?;
            continue;
        }
        let remainder = effective.0.rem_euclid(Dur::MINUTE.0);
        let first_close = if remainder == 0 {
            effective
        } else {
            effective.checked_add(Dur(Dur::MINUTE.0 - remainder))?
        };
        let first_close = first_close.max(lines[0].effective_from.checked_add(Dur::MINUTE)?);
        require(
            snapshot
                .judged_through
                .is_some_and(|judged| first_close <= judged)
                && lines
                    .get(index + 1)
                    .is_none_or(|next| first_close < next.effective_from),
            "filled stop version never protected a registered judged minute",
        )?;
    }
    Ok(())
}
