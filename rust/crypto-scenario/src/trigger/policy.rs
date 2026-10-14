//! Entry policy: the §12 PARAM-00 keys only the trigger grammar and the entry intent read
//! (`trig.*`, `exec.time_box`, `mgmt.k_trail`). Every value is `# unverified initial`; the field
//! doc names the PARAM-00 row it comes from.
//!
//! Keys with another owner are not copied here; the caller passes the owner's instance in
//! [`EntryRules`]: `lsm.shape_k` · `lsm.retest_band_k` · `lsm.sep_1m` from the map's `LsmPolicy`
//! (the same instance the book takes), `exec.peg_cap` · `card.build_zone` from
//! `cards::ScenarioPolicy`. One declaration per key.
use crypto_domain::num::Rate;
use crypto_map::lsm::validate_lsm_policy;
use crypto_map::policy::LsmPolicy;

use super::TriggerError;
use crate::cards::ScenarioPolicy;

const fn hundredths(units: i64) -> Rate {
    Rate(units * 1_000_000)
}

/// `entry.confirmation_pricing` (D-57 ②): where CONFIRMATION and CONVICTION rest.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ConfirmationPricing {
    /// D-57 ② (engine v61): post-only at the touch at posting (long best_bid, short best_ask;
    /// without a BOOK one tick inside the last 1m close), not capped by `exec.peg_cap` /
    /// `card.build_zone`; re-pegged every minute inside the stage time box, the room gate (package
    /// `min_room_r` floor included) re-run at every price, a failure SKIPS the stage.
    Touch,
    /// The v59/v60 arm: the zone-edge cap `min(edge ± peg_cap·A_s, p*)` (CONVICTION: build zone).
    Zone,
}

/// Trigger-TF policy (STRATEGY §12 PARAM-00; all `# unverified initial`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EntryPolicy {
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
    /// `entry.score` (D-54 · D-63): literature-prior entry score, expected-R gate and size tier
    /// (`crate::score`), `ScorePolicy::V62` (V61 tiers ×0.5 · 1 · 2 · 3 + D-72 indicators). `ScorePolicy::OFF` = the v59
    /// arm (tier Base ×1.0).
    pub score: crate::score::ScorePolicy,
    /// `entry.quiet_idle_evidence` (D-55): refused package rows (readiness refusals, first-stage
    /// candidate rejections) are written only at the card's scenario-TF close; between closes a
    /// refusal only says "not this minute". D-49 minute arming took an 11-day replay to 785k
    /// PackageEvaluated rows (≈2.1 KB each, ≈150 MB/day ledger). `false` = the v59 arm.
    pub quiet_idle_evidence: bool,
    /// `entry.confirmation_pricing` (D-57 ②, `# unverified initial`): [`ConfirmationPricing::Touch`];
    /// `Zone` = the v59/v60 arm.
    pub confirmation_pricing: ConfirmationPricing,
    /// `entry.scout_budget_carry` (D-57 ①, T83 amended, `# unverified initial`): the unfilled
    /// remainder of every SCOUT leg TRIGGERED cancels or whose time box runs out, and the SCOUT
    /// share of a campaign that CONFIRMATION opens (no SCOUT reserved: skipped by rank, not
    /// planned, withheld), is added once to the same campaign's CONFIRMATION budget
    /// (`crypto_campaign::reservation`; D-2 ⓐ 2026-10-14 for the expiry and opening cases).
    /// `false` = the v59/v60 arm (dropped).
    pub scout_budget_carry: bool,
    /// `entry.pending_carry_cap` 64 cards (v61 review #2, `# unverified initial`): carries of
    /// campaigns removed before any fill, kept per card until its CONFIRMATION opens the campaign
    /// again or the card leaves the book; the oldest is dropped beyond the cap (5 symbols × a few
    /// open cards each, with room).
    pub pending_carry_cap: u32,
    /// `entry.one_campaign_per_side` (D-58 ①, `# unverified initial`): a NEW campaign's increase
    /// is refused while a live (not closed) campaign holds the same `(symbol, side)`
    /// (`SYMBOL_SIDE_OPEN`); adds go through that campaign's stages, legs and PYRAMID. `false` =
    /// the v59/v60 arm.
    pub one_campaign_per_side: bool,
    /// `entry.broken_level_ban` (D-58 ②, `# unverified initial`): a campaign closed at a loss
    /// through EMERGENCY · THESIS · STRUCTURE_STOP · SCOUT_UNCONFIRMED bans `(symbol, parent
    /// level_id, side)` until an approach / touch from the opposite side or the level's expiry
    /// (`LEVEL_BANNED`). `false` = the v59/v60 arm ("쿨다운 없음").
    pub broken_level_ban: bool,
    /// `entry.level_ban_cap` 512 bans (D-58 ②, `# unverified initial`): the checkpointed ban set
    /// keeps at most this many, the oldest evicted (5 symbols × ~100 levels × 2 sides with room).
    pub level_ban_cap: u32,
    /// `entry.arbitration_gate` (D-61, ⚠-1, `# unverified initial`): a card whose in-symbol
    /// arbitration verdict (`crate::arbitrate`) is DENY or ABSORB posts no increase stage
    /// (`ARBITRATION_<KIND>`). `false` = the v59/v60 arm (verdicts only counted).
    pub arbitration_gate: bool,
    /// `entry.sizing_room_floor` (D-60 ②, ⚠-5, `# unverified initial`): the stage sizing re-gate
    /// applies the pinned package's `min_room_r` floor (max with the alignment row), the same
    /// threshold as the intent. `false` = the v59/v60 arm (the alignment row only).
    pub sizing_room_floor: bool,
    /// `entry.counter_trend_confirm_only` (D-73, engine v62): a card the entry score classifies
    /// CounterTrend posts no SCOUT before its trigger (`COUNTER_TREND_CONFIRM_ONLY`) and enters
    /// at CONFIRMATION (HELD · opposite BREAK_FAIL) with the planned SCOUT budget added once
    /// (`R_filled ≤ R0_plan` unchanged). 정민님 "지켜보다가 확인하고 진입". `false` = the earlier arms.
    pub counter_trend_confirm_only: bool,
}

impl EntryPolicy {
    /// The §12 initial values (all `# unverified initial`).
    pub const fn v3_initial() -> Self {
        Self {
            trig_eps_k: hundredths(25),
            sweep_reclaim_bars: 5,
            k_trail: 2,
            scout_time_box_5m_bars: 3,
            stage_time_box_stf_bars: 1,
            score: crate::score::ScorePolicy::V63,
            quiet_idle_evidence: true,
            confirmation_pricing: ConfirmationPricing::Touch,
            scout_budget_carry: true,
            pending_carry_cap: 64,
            one_campaign_per_side: true,
            broken_level_ban: true,
            level_ban_cap: 512,
            arbitration_gate: true,
            sizing_room_floor: true,
            counter_trend_confirm_only: true,
        }
    }
}

/// Every policy the trigger grammar and the entry intent read, each from its single owner.
#[derive(Debug, Clone, Copy)]
pub struct EntryRules<'a> {
    pub entry: &'a EntryPolicy,
    /// `lsm.shape_k` (REJECT shape on the trigger TF, PB-CORE REJECT row), `lsm.retest_band_k`
    /// (retest band of `departure_ok`), `lsm.sep_1m` / 5m fallback (`departure_ok` run, SC-CORE
    /// 단계표 note "1m 결손이면 5m 1개"): the map's policy, so the trigger TF and the sTF never use
    /// two values for one key.
    pub lsm: &'a LsmPolicy,
    /// `exec.peg_cap` (SCOUT / CONFIRMATION cap = zone edge ± peg_cap · A_s) and `card.build_zone`
    /// (CONVICTION build zone `[hi, hi + build_zone·A_s]`, long; short mirror).
    pub card: &'a ScenarioPolicy,
}

/// A refused policy is an error, never a clipped value.
pub fn validate_entry_policy(policy: &EntryPolicy) -> Result<(), TriggerError> {
    let fail = |rule| Err(TriggerError::Policy { rule });
    if policy.trig_eps_k.0 <= 0 {
        return fail("trig.eps_k > 0");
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
    if policy.level_ban_cap == 0 {
        return fail("entry.level_ban_cap >= 1");
    }
    Ok(())
}

/// [`validate_entry_policy`] plus the owners' keys the grammar reads.
pub fn validate_entry_rules(rules: &EntryRules<'_>) -> Result<(), TriggerError> {
    validate_entry_policy(rules.entry)?;
    validate_lsm_policy(rules.lsm)?;
    if rules.card.build_zone_k.0 <= 0 || rules.card.peg_cap_k.0 < 0 {
        return Err(TriggerError::Policy {
            rule: "card.build_zone > 0, exec.peg_cap >= 0",
        });
    }
    Ok(())
}
