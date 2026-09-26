//! Entry policy: the §12 PARAM-00 keys the trigger grammar and the entry intent read (`trig.*`,
//! `exec.peg_cap`, `exec.time_box`, `card.build_zone`, `mgmt.k_trail`). Every value is
//! `# unverified initial`; the field doc names the PARAM-00 row it comes from.
use crypto_domain::num::Rate;
use crypto_map::lsm::validate_lsm_policy;
use crypto_map::policy::LsmPolicy;

use super::TriggerError;

const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// Trigger-TF and stage-price policy (STRATEGY §12 PARAM-00; all `# unverified initial`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EntryPolicy {
    /// Shape, retest band and separation keys shared with the sTF level state machine:
    /// `lsm.shape_k` 0.6 (REJECT shape on the trigger TF, PB-CORE REJECT row), `lsm.retest_band_k`
    /// 0.15 × A_s (retest band of `departure_ok`), `lsm.sep_1m` 3 1m bars / 5m 1 bar
    /// (`departure_ok` run, SC-CORE 단계표 note "1m 결손이면 5m 1개"). Read from the map's policy so
    /// the trigger TF and the sTF never use two values for one key.
    pub lsm: LsmPolicy,
    /// `trig.eps_k` 0.25 × ATR_15m: ε_trig = max(tick, trig.eps_k · A_trig) (PARAM-00 `trig.eps_k`,
    /// §3 척도 ε_trig).
    pub trig_eps_k: Rate,
    /// `trig.sweep_reclaim_bars` 5 1m bars: the SWEEP_RECLAIM / SWEEP_RETURN window (PARAM-00).
    pub sweep_reclaim_bars: u32,
    /// `mgmt.k_trail` 2 sTF bars: swing confirmation of the CONVICTION "새 HL / LH" (PARAM-00,
    /// §3 척도 k_trail).
    pub k_trail: u32,
    /// `exec.time_box` SCOUT (SB/RF) 3 5m bars (PARAM-00). SCOUT (RB/SX) runs until TRIGGERED ·
    /// BREAK_FAIL · TTL and has no bar count.
    pub scout_time_box_5m_bars: u32,
    /// `exec.time_box` CONFIRMATION / CONVICTION 1 sTF bar (PARAM-00).
    pub stage_time_box_stf_bars: u32,
    /// `exec.peg_cap` 0.15 × A_s: SCOUT / CONFIRMATION cap = zone edge ± peg_cap · A_s (PARAM-00,
    /// EXEC 지정가 정책 "cap = 경계 + 0.15·A_s").
    pub peg_cap: Rate,
    /// `card.build_zone` 0.5 × A_s: CONVICTION build zone `[hi, hi + 0.5·A_s]` (long; short mirror)
    /// and its cap `build_zone_hi` (PARAM-00).
    pub build_zone: Rate,
}

impl EntryPolicy {
    /// The §12 initial values (all `# unverified initial`).
    pub const fn v3_initial() -> Self {
        Self {
            lsm: LsmPolicy::v3_initial(),
            trig_eps_k: hundredths(25),
            sweep_reclaim_bars: 5,
            k_trail: 2,
            scout_time_box_5m_bars: 3,
            stage_time_box_stf_bars: 1,
            peg_cap: hundredths(15),
            build_zone: hundredths(50),
        }
    }
}

/// A refused policy is an error, never a clipped value.
pub fn validate_entry_policy(policy: &EntryPolicy) -> Result<(), TriggerError> {
    validate_lsm_policy(&policy.lsm)?;
    let fail = |rule| Err(TriggerError::Policy { rule });
    if policy.trig_eps_k.0 <= 0 || policy.build_zone.0 <= 0 || policy.peg_cap.0 < 0 {
        return fail("trig.eps_k > 0, card.build_zone > 0, exec.peg_cap >= 0");
    }
    let counts = [
        policy.sweep_reclaim_bars,
        policy.k_trail,
        policy.scout_time_box_5m_bars,
        policy.stage_time_box_stf_bars,
    ];
    if counts.contains(&0) {
        return fail("sweep window, k_trail and time boxes are at least one bar");
    }
    Ok(())
}
