//! Scheduled macro releases → D-30 event windows (STRATEGY STATE-05 table · D-30 · §21-1; §12 `event.window`). Pure.
//!
//! - Window of a release at `R` = `[R − before, R + after)`: CPI · NFP · PCE −5 / +15 min, FOMC statement −15 / +30
//!   min ([`EventWindowPolicy::D30`], canon `# unverified initial`, the grid is R07's). The start is inside, the end
//!   outside (a decision at exactly `R + after` is past the window, T85 boundary).
//! - An event enters a decision only when its `available_at ≤ decision_at` (the calendar's PIT, I1). A window is
//!   never read before its event is known.
//! - Only these four kinds exist (D-30: scheduled macro only; GDP · ISM · funding settlements are not windows).
use crypto_domain::num::{Dur, Ts};

use crate::tags::MacroWindow;

/// A D-30 release kind.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum MacroEventKind {
    Cpi,
    Nfp,
    Pce,
    Fomc,
}

impl MacroEventKind {
    pub const ALL: [MacroEventKind; 4] = [
        MacroEventKind::Cpi,
        MacroEventKind::Nfp,
        MacroEventKind::Pce,
        MacroEventKind::Fomc,
    ];

    /// Calendar artifact code (`kind`).
    pub const fn code(self) -> &'static str {
        match self {
            Self::Cpi => "CPI",
            Self::Nfp => "NFP",
            Self::Pce => "PCE",
            Self::Fomc => "FOMC",
        }
    }

    pub fn parse(code: &str) -> Option<MacroEventKind> {
        Self::ALL.into_iter().find(|kind| kind.code() == code)
    }
}

/// One scheduled release as the book and the gate read it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct ScheduledMacroEvent {
    pub release_at: Ts,
    pub kind: MacroEventKind,
    /// When the schedule entry is known (the calendar's PIT rule).
    pub available_at: Ts,
}

/// D-30 window minutes (STATE-05 table).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EventWindowPolicy {
    pub data_before: Dur,
    pub data_after: Dur,
    pub fomc_before: Dur,
    pub fomc_after: Dur,
}

impl EventWindowPolicy {
    /// CPI · NFP · PCE −5/+15 min, FOMC −15/+30 min (D-30; `# unverified initial` in the canon).
    pub const D30: EventWindowPolicy = EventWindowPolicy {
        data_before: Dur(5 * Dur::MINUTE.0),
        data_after: Dur(15 * Dur::MINUTE.0),
        fomc_before: Dur(15 * Dur::MINUTE.0),
        fomc_after: Dur(30 * Dur::MINUTE.0),
    };

    /// `(before, after)` of `kind`.
    pub const fn bounds(&self, kind: MacroEventKind) -> (Dur, Dur) {
        match kind {
            MacroEventKind::Fomc => (self.fomc_before, self.fomc_after),
            _ => (self.data_before, self.data_after),
        }
    }

    fn widest(&self) -> (Dur, Dur) {
        (
            Dur(self.data_before.0.max(self.fomc_before.0)),
            Dur(self.data_after.0.max(self.fomc_after.0)),
        )
    }
}

/// Why a calendar is refused (the runtime refuses to run on it).
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum MacroCalendarError {
    #[error("events are not in ascending release order at index {0}")]
    Unordered(usize),
    #[error("event at index {0} is known after its window opens")]
    LateNotice(usize),
    #[error("window arithmetic overflows at index {0}")]
    Overflow(usize),
}

/// The window of `event` (module docs), `None` on overflow.
pub fn build_window(
    event: &ScheduledMacroEvent,
    policy: &EventWindowPolicy,
) -> Option<MacroWindow> {
    let (before, after) = policy.bounds(event.kind);
    Some(MacroWindow {
        start: Ts(event.release_at.0.checked_sub(before.0)?),
        end: Ts(event.release_at.0.checked_add(after.0)?),
    })
}

/// A calendar the functions here may read: ascending by `(release_at, kind)` (the binary search of
/// [`evaluate_active_windows`] relies on it) and every event known no later than its window start.
pub fn validate_calendar(
    events: &[ScheduledMacroEvent],
    policy: &EventWindowPolicy,
) -> Result<(), MacroCalendarError> {
    for (index, event) in events.iter().enumerate() {
        if index > 0 && events[index - 1] > *event {
            return Err(MacroCalendarError::Unordered(index));
        }
        let window = build_window(event, policy).ok_or(MacroCalendarError::Overflow(index))?;
        if event.available_at > window.start {
            return Err(MacroCalendarError::LateNotice(index));
        }
    }
    Ok(())
}

/// The windows active at `at` among the events known by then (module docs). `events` must pass
/// [`validate_calendar`].
pub fn evaluate_active_windows(
    events: &[ScheduledMacroEvent],
    at: Ts,
    policy: &EventWindowPolicy,
) -> Vec<MacroWindow> {
    let (lead, lag) = policy.widest();
    let from = Ts(at.0.saturating_sub(lag.0));
    let until = Ts(at.0.saturating_add(lead.0));
    let first = events.partition_point(|event| event.release_at < from);
    events[first..]
        .iter()
        .take_while(|event| event.release_at <= until)
        .filter(|event| event.available_at <= at)
        .filter_map(|event| build_window(event, policy))
        .filter(|window| window.start <= at && at < window.end)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const MIN: i64 = 60_000_000;

    fn event(kind: MacroEventKind, release_min: i64) -> ScheduledMacroEvent {
        ScheduledMacroEvent {
            release_at: Ts(release_min * MIN),
            kind,
            available_at: Ts((release_min - 24 * 60) * MIN),
        }
    }

    #[test]
    fn t85_window_bounds_are_start_inclusive_end_exclusive() {
        let policy = EventWindowPolicy::D30;
        let events = [
            event(MacroEventKind::Cpi, 10_000),
            event(MacroEventKind::Fomc, 20_000),
        ];
        validate_calendar(&events, &policy).unwrap();
        let active =
            |minute: i64| !evaluate_active_windows(&events, Ts(minute * MIN), &policy).is_empty();
        assert!(!active(10_000 - 6));
        assert!(active(10_000 - 5));
        assert!(active(10_000 + 14));
        assert!(!active(10_000 + 15));
        assert!(!active(20_000 - 16));
        assert!(active(20_000 - 15));
        assert!(active(20_000 + 29));
        assert!(!active(20_000 + 30));
    }

    #[test]
    fn an_event_not_yet_known_opens_no_window() {
        let policy = EventWindowPolicy::D30;
        let mut late = event(MacroEventKind::Nfp, 10_000);
        late.available_at = Ts(10_000 * MIN);
        assert_eq!(
            validate_calendar(&[late], &policy),
            Err(MacroCalendarError::LateNotice(0))
        );
        assert!(evaluate_active_windows(&[late], Ts((10_000 - 1) * MIN), &policy).is_empty());
        assert_eq!(
            validate_calendar(
                &[event(MacroEventKind::Cpi, 2), event(MacroEventKind::Cpi, 1)],
                &policy
            ),
            Err(MacroCalendarError::Unordered(1))
        );
    }
}
