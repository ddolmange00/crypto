//! Volume-profile members (STRATEGY §3 OBS-03 #2): POC (`VolumePoc`) and HVN (`VolumeHvn`), both
//! CENTER ([`super::profile`]), on the POC/HVN bin `[p − bin/2, p + bin/2]` (1층 폭 "bin 폭 기준").
//!
//! - Windows (`map.vp_window`): after every close of a 1H / 4H bar, the last N confirmed bars of
//!   that timeframe. `formed_at` = first window bar open, `available_at` = last window bar close
//!   (OBS-04 PIT 표); live until the next bar closes and the window is recomputed.
//! - Sessions D1 · W1 · MO1: the UTC calendar period (`Tf::bar_open`), published at its close.
//!   Decision (the canon names no sub-bar series): D1 and W1 sessions are profiled from 1H bars
//!   (Arm A `structure/naked_poc.py` uses closed hourly bars for the UTC day), MO1 sessions from 4H
//!   bars. Only complete sessions are profiled. Decision: only the last closed session is live,
//!   like the period levels ("직전 기간"): a session member retires when the next session closes
//!   by `decision_at`; older unvisited daily POCs live on as naked POCs (OBS-03 #4).
//! - GAPPED rule: a window or session holding a GAPPED or missing sub-bar abstains (no member); the
//!   previous window / session still retires at the close that supersedes it (grid), so the
//!   profile is absent, never stale. A profile scaled on an ATR whose window holds a hole is
//!   unscaled and counted.
use crypto_domain::num::{Px, Rounding, Ts};
use crypto_domain::time::Tf;

use super::ProducerError;
use super::observation::{MemberBand, MemberKey, Observation, Timeline};
use super::profile::{VolumeProfile, build_volume_profile};
use super::series::TfSeries;
use crate::member::{AnchorKind, MemberSource};
use crate::policy::MapPolicy;

/// One complete session and its profile (abstained sessions are dropped).
pub(crate) struct SessionProfile {
    pub open: Ts,
    pub close: Ts,
    /// Index of the session's last bar in the sub-bar series.
    pub last_index: usize,
    pub reference_close: Px,
    pub profile: VolumeProfile,
    /// Close of the next session when the supplied bars reach it.
    pub superseded_at: Option<Ts>,
}

/// Shared fields of the members of one profile.
struct ProfileContext {
    tf: Tf,
    formed_at: Ts,
    available_at: Ts,
    retires_at: Option<Ts>,
    atr: f64,
    reference_close: Px,
}

/// Records the POC and HVN members of one non-abstained profile (POC ordinal 0, HVN ordinal =
/// rank by price).
fn record_profile_members(
    timeline: &mut Timeline,
    profile: &VolumeProfile,
    context: &ProfileContext,
) -> Result<(), ProducerError> {
    let half = profile.bin_size / 2.0;
    let poc = build_center_observation(MemberSource::VolumePoc, 0, profile.poc, half, context)?;
    timeline.record(poc);
    for (ordinal, price) in (0u32..).zip(&profile.hvn) {
        let hvn =
            build_center_observation(MemberSource::VolumeHvn, ordinal, *price, half, context)?;
        timeline.record(hvn);
    }
    Ok(())
}

fn build_center_observation(
    source: MemberSource,
    ordinal: u32,
    price: f64,
    half: f64,
    context: &ProfileContext,
) -> Result<Observation, ProducerError> {
    Ok(Observation {
        key: MemberKey {
            source,
            tf: context.tf,
            formed_at: context.formed_at,
            kind: AnchorKind::Center,
            ordinal,
        },
        anchor: Px::from_stat(price, Rounding::Floor)?,
        available_at: context.available_at,
        retires_at: context.retires_at,
        atr: context.atr,
        band: MemberBand::Fixed {
            lo: Px::from_stat(price - half, Rounding::Floor)?,
            hi: Px::from_stat(price + half, Rounding::Ceil)?,
        },
        reference_close: context.reference_close,
        pivot: None,
    })
}

/// Records the window profile after every close of `series` that completes `window` bars.
pub(crate) fn record_window_profiles(
    timeline: &mut Timeline,
    series: &TfSeries<'_>,
    window: usize,
    policy: &MapPolicy,
) -> Result<(), ProducerError> {
    record_window_profiles_after(timeline, series, window, policy, None)
}

/// Computes only windows whose final close is strictly after `after`, retaining their older
/// bars as window input without re-emitting older arrivals or unscaled counts.
pub(crate) fn record_window_profiles_after(
    timeline: &mut Timeline,
    series: &TfSeries<'_>,
    window: usize,
    policy: &MapPolicy,
    after: Option<Ts>,
) -> Result<(), ProducerError> {
    let Some(first_end) = window.checked_sub(1) else {
        return Ok(());
    };
    let first_new = after.map_or(0, |at| series.closes.partition_point(|close| *close <= at));
    for end in first_end.max(first_new)..series.bars.len() {
        if !series.is_contiguous(end - first_end, end) {
            continue;
        }
        let bars = &series.bars[end - first_end..=end];
        let Some(profile) = build_volume_profile(bars, policy.vp_bins, &policy.vp_nodes) else {
            continue;
        };
        if profile.abstained {
            continue;
        }
        let Some(atr) = series.atr[end] else {
            timeline.record_unscaled(series.closes[end], member_count(&profile));
            continue;
        };
        let context = ProfileContext {
            tf: series.tf,
            formed_at: bars[0].open_time,
            available_at: series.closes[end],
            retires_at: series.successor_close(series.closes[end])?,
            atr,
            reference_close: bars[first_end].close,
        };
        record_profile_members(timeline, &profile, &context)?;
    }
    Ok(())
}

/// POC plus HVNs (at most `map.vp_bins` + 1, so the count saturates only in theory).
fn member_count(profile: &VolumeProfile) -> u32 {
    u32::try_from(profile.hvn.len())
        .unwrap_or(u32::MAX)
        .saturating_add(1)
}

/// Profiles of every complete `session_tf` period covered by `sub` (1H or 4H bars).
pub(crate) fn build_session_profiles(
    sub: &TfSeries<'_>,
    session_tf: Tf,
    policy: &MapPolicy,
) -> Result<Vec<SessionProfile>, ProducerError> {
    build_session_profiles_after(sub, session_tf, policy, None)
}

/// Profiles completed sessions strictly after `after`, starting with its containing session
/// so a cutoff within a day/week/month keeps that session's complete input.
pub(crate) fn build_session_profiles_after(
    sub: &TfSeries<'_>,
    session_tf: Tf,
    policy: &MapPolicy,
    after: Option<Ts>,
) -> Result<Vec<SessionProfile>, ProducerError> {
    let mut sessions = Vec::new();
    let mut start = match after {
        Some(at) => {
            let first_open = session_tf.bar_open(at)?;
            sub.bars.partition_point(|bar| bar.open_time < first_open)
        }
        None => 0,
    };
    while start < sub.bars.len() {
        let open = session_tf.bar_open(sub.bars[start].open_time)?;
        let close = session_tf.bar_close(open)?;
        let end = start + sub.closes[start..].partition_point(|bar_close| *bar_close <= close);
        // 1H and 4H bars nest in UTC days, Monday weeks and calendar months.
        let Some(last_index) = end.checked_sub(1).filter(|last| *last >= start) else {
            return Err(ProducerError::Series {
                tf: sub.tf,
                index: start,
                rule: "sub-bar crosses a session boundary",
            });
        };
        let complete = sub.bars[start].open_time == open
            && sub.closes[last_index] == close
            && sub.is_contiguous(start, last_index);
        if complete
            && after.is_none_or(|at| close > at)
            && let Some(profile) =
                build_volume_profile(&sub.bars[start..end], policy.vp_bins, &policy.vp_nodes)
            && !profile.abstained
        {
            let next_close = session_tf.bar_close(close)?;
            sessions.push(SessionProfile {
                open,
                close,
                last_index,
                reference_close: sub.bars[last_index].close,
                profile,
                superseded_at: (next_close <= sub.decision_at).then_some(next_close),
            });
        }
        start = end;
    }
    Ok(sessions)
}

/// Records the session POC/HVN members of `sessions` at the session timeframe of `session_series`
/// (its ATR at the session close scales them).
pub(crate) fn record_session_members(
    timeline: &mut Timeline,
    sessions: &[SessionProfile],
    session_series: &TfSeries<'_>,
) -> Result<(), ProducerError> {
    for session in sessions {
        let Some(atr) = session_series.atr_at(session.close)? else {
            timeline.record_unscaled(session.close, member_count(&session.profile));
            continue;
        };
        let context = ProfileContext {
            tf: session_series.tf,
            formed_at: session.open,
            available_at: session.close,
            retires_at: session.superseded_at,
            atr,
            reference_close: session.reference_close,
        };
        record_profile_members(timeline, &session.profile, &context)?;
    }
    Ok(())
}
