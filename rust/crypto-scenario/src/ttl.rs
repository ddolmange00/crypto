//! Card TTL (STRATEGY §5 SC-CORE 「재진입과 TTL」 · 수명표 TTL rows; §12 PARAM-00 `card.ttl`;
//! PLAN I26 C50-01, T59 · T60). No IO.
//!
//! TTL = 1H 24 · 4H 30 · 15m 24 (D-50) sTF bars counted on sTF bar close times, gapped bars included: the count is
//! pure time arithmetic on the fixed sTF grid, so a missing bar still advances it (T94 "TTL은 시각
//! 기준으로 진행").
//!
//! Decisions (canon silent):
//! - The count starts after `created_at`: closes in `(created_at, decision_at]`. The card lapses at
//!   the `ttl`-th close ([`compute_ttl_deadline`]), evaluated before that close's LevelEvents — an
//!   event arriving with the lapse finds the card lapsed (conservative, like T11).
//! - A TRIGGERED card with no fill lapses the same way (EXPIRED): it is a waiting card without a
//!   position; only a filled card belongs to its campaign.
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::Tf;

use crate::cards::policy::ScenarioPolicy;

/// Why a TTL computation was refused.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum TtlError {
    #[error("{stf:?} is not a scenario timeframe")]
    NotScenarioTf { stf: Tf },
    #[error("TTL arithmetic overflow")]
    Overflow,
}

fn stf_interval(stf: Tf) -> Result<Dur, TtlError> {
    match (stf, stf.fixed_interval()) {
        (Tf::M15 | Tf::H1 | Tf::H4, Some(interval)) => Ok(interval),
        _ => Err(TtlError::NotScenarioTf { stf }),
    }
}

/// `card.ttl` of the sTF.
pub fn read_ttl_bars(stf: Tf, policy: &ScenarioPolicy) -> Result<u32, TtlError> {
    policy
        .ttl_bars
        .read(stf)
        .ok_or(TtlError::NotScenarioTf { stf })
}

/// sTF bar closes in `(from, to]` (0 when `to <= from`).
pub fn count_stf_closes(stf: Tf, from: Ts, to: Ts) -> Result<u64, TtlError> {
    let interval = stf_interval(stf)?.0;
    let closes = to.0.div_euclid(interval) - from.0.div_euclid(interval);
    Ok(u64::try_from(closes).unwrap_or(0))
}

/// Close time of the `ttl_bars`-th sTF close after `created_at`.
pub fn compute_ttl_deadline(stf: Tf, created_at: Ts, ttl_bars: u32) -> Result<Ts, TtlError> {
    let interval = stf_interval(stf)?.0;
    let first_index = created_at.0.div_euclid(interval);
    first_index
        .checked_add(i64::from(ttl_bars))
        .and_then(|index| index.checked_mul(interval))
        .map(Ts)
        .ok_or(TtlError::Overflow)
}

/// The card has lived its `ttl_bars` sTF closes by `decision_at`.
pub fn is_ttl_elapsed(
    stf: Tf,
    created_at: Ts,
    ttl_bars: u32,
    decision_at: Ts,
) -> Result<bool, TtlError> {
    Ok(count_stf_closes(stf, created_at, decision_at)? >= u64::from(ttl_bars))
}
