//! The policy set an arm or an R07-a grid row changes ([`ArmPolicySet`]: one owner struct per
//! registry key, at the §12 initial values by default), the owners' validators
//! ([`validate_policies`]) and the conversion to the kernel's policies
//! ([`ArmPolicySet::into_kernel_policies`], PLAN C90-03 "kernel stage runs a grid row"). Pure.
use crypto_campaign::checkpoint::CheckpointPolicy;
use crypto_campaign::manage::MgmtPolicy;
use crypto_campaign::policy::CampaignRiskPolicy;
use crypto_campaign::pyramid::PyramidPolicy;
use crypto_campaign::reservation::ReservationPolicy;
use crypto_campaign::sizing::SizingPolicy;
use crypto_domain::num::E8;
use crypto_map::lsm::validate_lsm_policy;
use crypto_map::policy::{ChurnRule, LsmPolicy, MapPolicy, TrendPolicy, ZoneGeometry};
use crypto_map::views::compute_view_scales;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::thesis::ThesisPolicy;
use crypto_scenario::trigger::{EntryPolicy, validate_entry_policy};
use crypto_shadow::arms::FillPolicy;
use crypto_shadow::costs::ShadowFeeSchedule;
use crypto_shadow::protection::ProtectionPolicy;

use crate::kernel::{KernelPolicies, LedgerQueuePolicy};
use crate::replay::context::ContextSwitches;

/// Switches whose consumer acts only in the 80 % shadow or has no kernel model yet: their
/// variants are PENDING in the C70-10 acceptance with the reason on each field. Defaults are the
/// canon values.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PendingSwitches {
    /// ⑥ `STF` (D-14). No 3m bar path exists in the kernel.
    pub manage_tf: &'static str,
    /// ⑦ lower-TF trail variant (arm only, D-14 conflict): C · A · B live in
    /// `MgmtPolicy.runner_rule`; the lower-TF trail needs lower-TF swings `manage` does not model.
    pub runner_lower_tf_trail: bool,
    /// ⑩ `BOUNDARY` peg (EXEC-00 2). Owner: `crypto-shadow::limit_policy` (80 %).
    pub peg_rule: &'static str,
}

impl PendingSwitches {
    pub const fn v3_initial() -> Self {
        Self {
            manage_tf: "STF",
            runner_lower_tf_trail: false,
            peg_rule: "BOUNDARY",
        }
    }
}

/// Every kernel policy an arm or a grid row can change, at the §12 initial values by default.
/// Each registry key has exactly one owner field here (the struct its consumer reads); readers of
/// a key with several consumers (`mgmt.emergency_m`: ratchet, room gate, card pricing, orders;
/// `card.room_min_r`: room gate, checkpoint) all read the owner's field.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ArmPolicySet {
    pub map: MapPolicy,
    pub lsm: LsmPolicy,
    pub trend: TrendPolicy,
    pub scenario: ScenarioPolicy,
    /// `mgmt.k_trail` owner (`crypto_scenario::trigger`; manage facts read it too).
    pub entry: EntryPolicy,
    pub thesis: ThesisPolicy,
    pub risk: CampaignRiskPolicy,
    pub reservation: ReservationPolicy,
    pub sizing: SizingPolicy,
    pub management: MgmtPolicy,
    /// `mgmt.horizon_bars` owner (`crypto_campaign::checkpoint`).
    pub checkpoint: CheckpointPolicy,
    pub pending: PendingSwitches,
    /// Context layer switches (arms ⑳ ㉑ ㉒ ㉓ ㉔ ㉕ ㉖).
    pub context: ContextSwitches,
}

impl ArmPolicySet {
    pub const fn v3_initial() -> Self {
        Self {
            map: MapPolicy::v3_initial(),
            lsm: LsmPolicy::v3_initial(),
            trend: TrendPolicy::v3_initial(),
            scenario: ScenarioPolicy::v3_initial(),
            entry: EntryPolicy::v3_initial(),
            thesis: ThesisPolicy::v3_initial(),
            risk: CampaignRiskPolicy::v3_initial(),
            reservation: ReservationPolicy::INITIAL,
            sizing: SizingPolicy::v3_initial(),
            management: MgmtPolicy::v3_initial(),
            checkpoint: CheckpointPolicy::INITIAL,
            pending: PendingSwitches::v3_initial(),
            context: ContextSwitches::V3_INITIAL,
        }
    }

    /// The kernel's policies with every owner this set carries; the owners it does not carry
    /// (protection, fill, PYRAMID prices, ledger queue) stay at their initial values and the fee
    /// schedule is the scenario's (as `KernelPolicies::v3_initial`). `v3_initial()` converts to
    /// exactly `KernelPolicies::v3_initial()`.
    pub fn into_kernel_policies(self) -> KernelPolicies {
        KernelPolicies {
            map: self.map,
            lsm: self.lsm,
            trend: self.trend,
            scenario: self.scenario,
            entry: self.entry,
            thesis: self.thesis,
            risk: self.risk,
            reservation: self.reservation,
            sizing: self.sizing,
            management: self.management,
            protection: ProtectionPolicy::INITIAL,
            fill: FillPolicy::INITIAL,
            market_input: crate::replay::market_input::MarketInputPolicy::INITIAL,
            fees: ShadowFeeSchedule {
                maker: self.scenario.fees.maker,
                taker: self.scenario.fees.taker,
            },
            checkpoint: self.checkpoint,
            pyramid: PyramidPolicy::INITIAL,
            ledger_queue: LedgerQueuePolicy::INITIAL,
            margin_source_limit: crate::kernel::INITIAL_MARGIN_SOURCE_LIMIT,
            context: self.context,
        }
    }
}

/// The owners' NUMERIC validators and the map / pending switch shapes.
pub fn validate_policies(set: &ArmPolicySet) -> Result<(), String> {
    let text = |error: &dyn std::fmt::Display| error.to_string();
    set.scenario.validate().map_err(|e| text(&e))?;
    set.reservation.validate().map_err(|e| text(&e))?;
    set.management.validate().map_err(|e| text(&e))?;
    validate_entry_policy(&set.entry).map_err(|e| text(&e))?;
    set.checkpoint.validate().map_err(|e| text(&e))?;
    validate_lsm_policy(&set.lsm).map_err(|e| text(&e))?;
    // The view scales carry the map's width rules (they scale linearly with A_s).
    compute_view_scales(1.0, &set.map).map_err(|e| text(&e))?;
    validate_map_switches(&set.map)?;
    validate_zone_geometry(&set.map, &set.lsm)
}

fn validate_map_switches(map: &MapPolicy) -> Result<(), String> {
    let fail = |rule: &str| Err(rule.to_string());
    if map.fatigue_tau_max == Some(0) {
        return fail("map.fatigue_tau_max >= 1 or INF");
    }
    if let ChurnRule::On {
        window_bars,
        min_crossings,
    } = map.churn
        && (window_bars == 0 || min_crossings < 2)
    {
        return fail("map.churn: window_bars >= 1, min_crossings >= 2");
    }
    Ok(())
}

/// ⑯ comes as one pair (EVID-00 ⑯ "지도 원폭 + ε uncertainty(c_eps 1.0)"): MapRaw with
/// `lsm.eps_uncertainty_c` in (0, 10], and the ε term only with MapRaw.
fn validate_zone_geometry(map: &MapPolicy, lsm: &LsmPolicy) -> Result<(), String> {
    let fail = |rule: &str| Err(rule.to_string());
    let raw_width = map.zone_geometry == ZoneGeometry::MapRaw;
    let c = lsm.eps_uncertainty_c;
    match (raw_width, c.0) {
        (true, 0) => fail("RAW_WIDTH_UNCERTAINTY needs lsm.eps_uncertainty_c"),
        (true, c) if !(1..=10 * E8).contains(&c) => fail("lsm.eps_uncertainty_c in (0, 10]"),
        (false, c) if c != 0 => fail("lsm.eps_uncertainty_c only with RAW_WIDTH_UNCERTAINTY"),
        _ => Ok(()),
    }
}
