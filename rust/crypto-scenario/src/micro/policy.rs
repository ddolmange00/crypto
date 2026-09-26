//! Microstructure policy: the `micro.*` keys the six features read. Every value is
//! `# unverified initial`; the field doc names its source. The keys are new to §12 PARAM-00.
use crypto_domain::num::{E8, Rate};

use super::MicroError;

const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// Feature windows and thresholds (all `# unverified initial`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MicroPolicy {
    /// `micro.flow_window_1m` 15 1m bars: CVD, taker share and OFI window. Source: STRATEGY §4
    /// 접근 성격 reads "TOUCH 직전 1m 봉 15개 … 테이커 매도·매수 비율" (`lsm.approach_char_bars`).
    pub flow_window_1m: u32,
    /// `micro.recent_window_1m` 5 1m bars: the recent part of the flow window ("반전" = prior vs
    /// recent) and the absorption / reload window. Source: the SCOUT 1m window
    /// `trig.sweep_reclaim_bars` 5 (PARAM-00); no literature value.
    pub recent_window_1m: u32,
    /// `micro.taker_dominance` 0.5, strict: taker buy (sell) share above it = 테이커 매수 (매도)
    /// 우위. Source: RF3 flow flip sign test `rf3_flow_flip_z` 0.0
    /// (`strategies/crowding/RF3_crowd_fade_scalp/detectors.py:266-283`); STRATEGY §23-4 lists
    /// CVD/taker thresholds as 미수집.
    pub taker_dominance: Rate,
    /// `micro.absorption_ratio` 1.0: aggression traded into the tested side ≥ this × its displayed
    /// depth at the window start. Source: none (the definition's break-even: more traded than was
    /// displayed); no Arm A or literature value.
    pub absorption_ratio: Rate,
    /// `micro.reload_consumed_ratio` 0.5: the tested side counts as hit once aggression ≥ this ×
    /// its displayed depth at the window start. Source: none; no Arm A or literature value.
    pub reload_consumed_ratio: Rate,
    /// `micro.reload_refill_ratio` 1.0: displayed depth at the window end ≥ this × the start
    /// depth = re-posted. Source: none (back to at least the start); no Arm A or literature value.
    pub reload_refill_ratio: Rate,
}

impl MicroPolicy {
    /// The initial values (all `# unverified initial`, see field docs).
    pub const fn v3_initial() -> Self {
        Self {
            flow_window_1m: 15,
            recent_window_1m: 5,
            taker_dominance: hundredths(50),
            absorption_ratio: hundredths(100),
            reload_consumed_ratio: hundredths(50),
            reload_refill_ratio: hundredths(100),
        }
    }
}

/// A refused policy is an error, never a clipped value.
pub fn validate_micro_policy(policy: &MicroPolicy) -> Result<(), MicroError> {
    let fail = |rule| Err(MicroError::Policy { rule });
    if policy.recent_window_1m == 0 || policy.recent_window_1m >= policy.flow_window_1m {
        return fail("0 < micro.recent_window_1m < micro.flow_window_1m");
    }
    let dominance = i128::from(policy.taker_dominance.0);
    if dominance * 2 < i128::from(E8) || dominance >= i128::from(E8) {
        return fail("0.5 <= micro.taker_dominance < 1 (buy and sell cannot both dominate)");
    }
    let ratios = [
        policy.absorption_ratio,
        policy.reload_consumed_ratio,
        policy.reload_refill_ratio,
    ];
    if ratios.iter().any(|ratio| ratio.0 <= 0) {
        return fail("absorption and reload ratios > 0");
    }
    Ok(())
}
