//! Full bundle declarations: every decision section is explicit, including common-policy owners.
use crypto_domain::capability::Capability;
use crypto_domain::num::Dur;
use crypto_domain::scenario::{CardVariant, EntryStage};
use crypto_domain::strategy::{BundleCompatibility, PackageRef};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

use super::expression::Expression;
use crate::recipe::decimal::DecimalText;
use crate::recipe::package::{Lifecycle, ReentryRule, RiskExecution, ScenarioTf};
use crypto_map::targets::TargetRule;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BundleScope {
    pub symbols: BTreeSet<Symbol>,
    pub scenario_tfs: BTreeSet<ScenarioTf>,
    pub variants: BTreeSet<CardVariant>,
    pub required_capabilities: BTreeSet<Capability>,
    pub optional_capabilities: BTreeSet<Capability>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RegimeSection {
    pub eligible_when: Expression,
}

/// Further bounds on card creation; coordinates and safety gates remain card/common-policy owned.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioLimits {
    pub min_room_r: DecimalText,
    /// Card TTL cap in scenario-TF bars, the same count on every TF. Exactly one of this and
    /// `max_ttl_hours` (validator); a present value serializes as before, so earlier bundles keep
    /// their bytes and hashes.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_ttl_bars: Option<u32>,
    /// D-89 (engine v64): card TTL cap in hours, `floor(hours × 60 / TF minutes)` bars on the
    /// card's scenario TF ([`ScenarioLimits::compute_ttl_cap_bars`]).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_ttl_hours: Option<u32>,
    /// T1 choice (D-51); absent = `NEXT_BLOCKING`, so earlier bundles keep their bytes and hashes.
    #[serde(default, skip_serializing_if = "TargetRule::is_default")]
    pub target: TargetRule,
}

impl ScenarioLimits {
    /// Card TTL cap on `tf` in bars: `max_ttl_bars`, or `floor(max_ttl_hours × 60 / TF minutes)`
    /// (D-89: 12 h = 48 M15 · 12 H1 · 3 H4 bars). `None` with both or neither set, a TF without a
    /// fixed interval or an hour count past the integer range — the validator refuses such a body.
    pub fn compute_ttl_cap_bars(&self, tf: Tf) -> Option<u32> {
        match (self.max_ttl_bars, self.max_ttl_hours) {
            (Some(bars), None) => Some(bars),
            (None, Some(hours)) => {
                let bar = tf.fixed_interval()?.0;
                if bar <= 0 {
                    return None;
                }
                let span = i64::from(hours).checked_mul(Dur::HOUR.0)?;
                u32::try_from(span / bar).ok()
            }
            _ => None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RankingRule {
    CommonTotalOrder,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScenarioSection {
    pub create_when: Expression,
    /// Additional invalidation requests; common mandatory invalidations cannot be suppressed.
    pub invalidate_when: Expression,
    pub ranking: RankingRule,
    pub limits: ScenarioLimits,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EntryBinding {
    pub recipe_id: String,
    pub stage: EntryStage,
    /// AND with the validated recipe stage; never replaces its stage qualification.
    pub when: Expression,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum StageLifecycleRule {
    ScCoreStageTable,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EntrySection {
    pub stages: Vec<EntryBinding>,
    pub cancellation: StageLifecycleRule,
    pub expiry: StageLifecycleRule,
    pub reentry: ReentryRule,
    pub risk_execution: RiskExecution,
}

/// Bind an entire validated recipe management contract, not only its id. Deterministic mandatory
/// protection/death/reduction rules override these filters when campaign evaluates the proposal.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ManagementBinding {
    pub recipe_id: String,
    pub build_when: Expression,
    pub pyramid_when: Expression,
    pub promote_when: Expression,
    pub replan_when: Expression,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ManagementRule {
    CampaignCommonMatrix,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ManagementSection {
    pub rule: ManagementRule,
    pub bindings: Vec<ManagementBinding>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EconomicStatus {
    Unmeasured,
    Inconclusive,
    Pass,
    Fail,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BundleVerification {
    pub economic_status: EconomicStatus,
    pub evidence_refs: Vec<String>,
    pub experiment_refs: Vec<String>,
    pub input_manifest_refs: Vec<String>,
    pub policy_fingerprint_refs: Vec<String>,
    pub fixtures: Vec<String>,
    pub counterexamples: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BundleDeclaration {
    pub schema: String,
    pub id: String,
    pub version: String,
    pub title: String,
    pub lifecycle: Lifecycle,
    pub compatibility: BundleCompatibility,
    pub scope: BundleScope,
    pub recipes: Vec<PackageRef>,
    pub regime: RegimeSection,
    pub scenario: ScenarioSection,
    pub entry: EntrySection,
    pub management: ManagementSection,
    pub verification: BundleVerification,
}
