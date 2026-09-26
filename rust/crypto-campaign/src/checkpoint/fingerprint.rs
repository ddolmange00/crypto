//! Position-pin fingerprint grade (STRATEGY §6 MGMT-01 특수 사건 "fingerprint 불일치"; §12 PARAM-00
//! "변경 등급은 2개다(MGMT-18 finding, T89)"; §9 EXEC-00 6 rule 6; ARCHITECTURE §5-10 포지션 pin ·
//! §5-7 SemanticFingerprint; T89). Pure.
//!
//! Rule (coordinator decision 2026-09-26 on ARCHITECTURE §5-10 "config_hash만 다르면 핀 config로
//! 관리 계속, engine·schema·campaign_policy가 다르면 PROTECT_ONLY" and "새 패키지 배포가 열린
//! 캠페인을 자동 변경하지 않는다"):
//! - **PROTECT_ONLY** (grade ②) iff any of `engine_version`, `domain_schema_hash`,
//!   `campaign_policy_version`, `numeric_contract_version`, `time_contract_version`,
//!   `ordering_contract_version` differs: `S_close` · `E_rt` · thesis rules stay pinned, risk
//!   increase 0, alert; released only by an explicit migration.
//! - **PinnedConfig** (grade ①) for every other difference: `config_hashes` sections,
//!   `recipe_set_hash` (recipe versions), `calibration_versions`, `calibration_set_hash`,
//!   `cost_model_version`, `execution_model_version`, `latency_model_version`,
//!   `capability_mask_hash`, `map_policy_version`, `lsm_policy_version`, `trend_policy_version`,
//!   `scenario_policy_version`. The open campaign keeps managing with its pins (pinned config,
//!   recipe versions, map revision); risk increase stays allowed.
//!
//! An explicit migration replaces the pin, so the grade is recomputed from pin vs current at every
//! evaluation and needs no latch state here.
use std::collections::BTreeSet;

use crypto_domain::fingerprint::SemanticFingerprint;

/// A `SemanticFingerprint` field other than `config_hashes`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum FingerprintField {
    EngineVersion,
    DomainSchemaHash,
    CampaignPolicyVersion,
    MapPolicyVersion,
    LsmPolicyVersion,
    TrendPolicyVersion,
    ScenarioPolicyVersion,
    RecipeSetHash,
    ExecutionModelVersion,
    CostModelVersion,
    CalibrationVersions,
    NumericContractVersion,
    TimeContractVersion,
    OrderingContractVersion,
    LatencyModelVersion,
    CapabilityMaskHash,
    CalibrationSetHash,
}

impl FingerprintField {
    /// Whether a difference in this field forces PROTECT_ONLY (module rule).
    pub const fn is_protect_only(self) -> bool {
        matches!(
            self,
            FingerprintField::EngineVersion
                | FingerprintField::DomainSchemaHash
                | FingerprintField::CampaignPolicyVersion
                | FingerprintField::NumericContractVersion
                | FingerprintField::TimeContractVersion
                | FingerprintField::OrderingContractVersion
        )
    }
}

/// Grade of the pinned vs current fingerprint.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FingerprintGrade {
    Identical,
    /// Grade ①: these `config_hashes` sections and pinned-managed fields differ — keep managing
    /// with the campaign's pins.
    PinnedConfig {
        sections: BTreeSet<String>,
        fields: BTreeSet<FingerprintField>,
    },
    /// Grade ②: PROTECT_ONLY until an explicit migration (`fields` = every differing field; at
    /// least one is `is_protect_only`).
    ProtectOnly {
        fields: BTreeSet<FingerprintField>,
    },
}

impl FingerprintGrade {
    pub fn allows_risk_increase(&self) -> bool {
        !matches!(self, FingerprintGrade::ProtectOnly { .. })
    }
}

fn differing_fields(
    pinned: &SemanticFingerprint,
    current: &SemanticFingerprint,
) -> BTreeSet<FingerprintField> {
    use FingerprintField as F;
    let (p, c) = (pinned, current);
    [
        (p.engine_version != c.engine_version, F::EngineVersion),
        (
            p.domain_schema_hash != c.domain_schema_hash,
            F::DomainSchemaHash,
        ),
        (
            p.campaign_policy_version != c.campaign_policy_version,
            F::CampaignPolicyVersion,
        ),
        (
            p.map_policy_version != c.map_policy_version,
            F::MapPolicyVersion,
        ),
        (
            p.lsm_policy_version != c.lsm_policy_version,
            F::LsmPolicyVersion,
        ),
        (
            p.trend_policy_version != c.trend_policy_version,
            F::TrendPolicyVersion,
        ),
        (
            p.scenario_policy_version != c.scenario_policy_version,
            F::ScenarioPolicyVersion,
        ),
        (p.recipe_set_hash != c.recipe_set_hash, F::RecipeSetHash),
        (
            p.execution_model_version != c.execution_model_version,
            F::ExecutionModelVersion,
        ),
        (
            p.cost_model_version != c.cost_model_version,
            F::CostModelVersion,
        ),
        (
            p.calibration_versions != c.calibration_versions,
            F::CalibrationVersions,
        ),
        (
            p.numeric_contract_version != c.numeric_contract_version,
            F::NumericContractVersion,
        ),
        (
            p.time_contract_version != c.time_contract_version,
            F::TimeContractVersion,
        ),
        (
            p.ordering_contract_version != c.ordering_contract_version,
            F::OrderingContractVersion,
        ),
        (
            p.latency_model_version != c.latency_model_version,
            F::LatencyModelVersion,
        ),
        (
            p.capability_mask_hash != c.capability_mask_hash,
            F::CapabilityMaskHash,
        ),
        (
            p.calibration_set_hash != c.calibration_set_hash,
            F::CalibrationSetHash,
        ),
    ]
    .into_iter()
    .filter_map(|(differs, field)| differs.then_some(field))
    .collect()
}

fn differing_sections(
    pinned: &SemanticFingerprint,
    current: &SemanticFingerprint,
) -> BTreeSet<String> {
    let keys: BTreeSet<&String> = pinned
        .config_hashes
        .keys()
        .chain(current.config_hashes.keys())
        .collect();
    keys.into_iter()
        .filter(|key| pinned.config_hashes.get(*key) != current.config_hashes.get(*key))
        .cloned()
        .collect()
}

/// Grade of `current` against the campaign's `pinned` fingerprint (module doc).
pub fn evaluate_fingerprint_grade(
    pinned: &SemanticFingerprint,
    current: &SemanticFingerprint,
) -> FingerprintGrade {
    let fields = differing_fields(pinned, current);
    if fields.iter().any(|field| field.is_protect_only()) {
        return FingerprintGrade::ProtectOnly { fields };
    }
    let sections = differing_sections(pinned, current);
    if sections.is_empty() && fields.is_empty() {
        FingerprintGrade::Identical
    } else {
        FingerprintGrade::PinnedConfig { sections, fields }
    }
}
