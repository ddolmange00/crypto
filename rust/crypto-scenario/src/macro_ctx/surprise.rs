//! CPI · core PCE · NFP · FOMC surprise vs their Kalshi `MARKET_IMPLIED` reading (PLAN I38-f; STRATEGY §18-0 2
//! "서프라이즈 표준화" — `z = (actual - consensus) / σ_surprise`, "consensus" here = the Kalshi ladder's implied
//! mean, `crypto_etl.macro_surprise`, never a survey). Pure.
//!
//! **Inputs** (runtime-loaded, `crypto_etl.macro_surprise`): one row per release with a measured `z` and a
//! direction already resolved at ETL time (§18-0 2 sign convention; `UNMEASURED` rows — an insufficient σ sample,
//! a missing actual or a thin Kalshi ladder — are never loaded, I13: an unmeasured release is absent, not a
//! laundered NEUTRAL).
//!
//! **Window**: a release's surprise is read only within [`SurprisePolicy::post_release_horizon`] after its
//! `release_at` (a card created or revised outside the window reads nothing for that release, `# unverified
//! initial`). With several releases still inside their windows, the most recent one answers — one card evidence
//! item per source (`crate::book::evidence`).
use crypto_domain::num::Dur;
use crypto_domain::num::Ts;

use super::MacroEventKind;

/// The evidence stance a measured surprise resolves to (module docs; §18-0 2 "국면 스위치 필수" keeps NFP `Mixed`
/// forever — this module has no regime input to resolve it).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum SurpriseDirection {
    SupportsLong,
    SupportsShort,
    /// A measured tie (`z == 0`): a real reading, not UNKNOWN.
    Neutral,
    /// NFP always (§18-2): no stance without a business-cycle regime input.
    Mixed,
}

/// One release's surprise row (module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SurpriseRow {
    pub kind: MacroEventKind,
    pub release_at: Ts,
    pub direction: SurpriseDirection,
    /// `z x 1e8` (`crypto_etl.macro_surprise` `z_e8`).
    pub z_e8: i64,
}

/// The surprise the campaign/book reads at a decision (module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MacroSurprise {
    pub kind: MacroEventKind,
    pub direction: SurpriseDirection,
    pub z_e8: i64,
    /// The release instant (equals the row's own `available_at`, §18-0 8 vintage).
    pub available_at: Ts,
}

/// Post-release evidence window (module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SurprisePolicy {
    pub post_release_horizon: Dur,
}

impl SurprisePolicy {
    /// 24h. `# unverified initial`.
    pub const INITIAL: SurprisePolicy = SurprisePolicy {
        post_release_horizon: Dur(24 * Dur::HOUR.0),
    };
}

/// Index of the first row breaking ascending `release_at` order.
pub fn validate_surprise_series(rows: &[SurpriseRow]) -> Result<(), usize> {
    for index in 1..rows.len() {
        if rows[index].release_at <= rows[index - 1].release_at {
            return Err(index);
        }
    }
    Ok(())
}

/// The most recent release still inside its window at `at` (module docs); `None` = no release is active
/// (UNKNOWN — never a laundered NEUTRAL, I13). `rows` ascending by `release_at` ([`validate_surprise_series`]).
pub fn evaluate_active_surprise(
    rows: &[SurpriseRow],
    at: Ts,
    policy: &SurprisePolicy,
) -> Option<MacroSurprise> {
    let end = rows.partition_point(|row| row.release_at <= at);
    let last = rows[..end].last()?;
    (at.0 - last.release_at.0 <= policy.post_release_horizon.0).then_some(MacroSurprise {
        kind: last.kind,
        direction: last.direction,
        z_e8: last.z_e8,
        available_at: last.release_at,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(kind: MacroEventKind, release_min: i64, direction: SurpriseDirection) -> SurpriseRow {
        SurpriseRow {
            kind,
            release_at: Ts(release_min * 60_000_000),
            direction,
            z_e8: 150_000_000,
        }
    }

    #[test]
    fn a_release_answers_inside_its_window_and_the_most_recent_one_wins() {
        let policy = SurprisePolicy::INITIAL;
        let rows = [
            row(MacroEventKind::Cpi, 0, SurpriseDirection::SupportsShort),
            row(MacroEventKind::Pce, 60, SurpriseDirection::SupportsLong),
        ];
        validate_surprise_series(&rows).unwrap();
        let at = |minute: i64| Ts(minute * 60_000_000);
        assert_eq!(evaluate_active_surprise(&rows, at(-1), &policy), None);
        assert_eq!(
            evaluate_active_surprise(&rows, at(30), &policy).map(|s| s.direction),
            Some(SurpriseDirection::SupportsShort)
        );
        assert_eq!(
            evaluate_active_surprise(&rows, at(61), &policy).map(|s| s.direction),
            Some(SurpriseDirection::SupportsLong)
        );
        let horizon_end = Ts(rows[1].release_at.0 + policy.post_release_horizon.0);
        assert!(evaluate_active_surprise(&rows, horizon_end, &policy).is_some());
        assert!(evaluate_active_surprise(&rows, Ts(horizon_end.0 + 1), &policy).is_none());
        assert_eq!(evaluate_active_surprise(&[], at(0), &policy), None);
    }

    #[test]
    fn unordered_rows_are_refused() {
        let rows = [
            row(MacroEventKind::Cpi, 60, SurpriseDirection::Neutral),
            row(MacroEventKind::Cpi, 0, SurpriseDirection::Neutral),
        ];
        assert_eq!(validate_surprise_series(&rows), Err(1));
    }
}
