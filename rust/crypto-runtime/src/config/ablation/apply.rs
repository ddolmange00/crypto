//! Arm file → typed delta → the kernel policy that owns each key → the owners' NUMERIC
//! validators → per-section config hash (decisions in the parent module doc). The same delta
//! path serves the R07-a grid rows ([`build_delta_config`], `super::grid`). Pure.
use std::collections::BTreeMap;

use crypto_campaign::manage::{HtfReversalAction, RunnerRule, RunnerTrailTf};
use crypto_campaign::sizing::RDenominator;
use crypto_domain::config::FORBIDDEN_CONFIG_PREFIXES;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Rate;
use crypto_domain::num::convert::parse_decimal_e8;
use crypto_domain::trend::Rank;
use crypto_map::policy::{ChurnRule, LevelScope, SingleHtfPivotBlocking, ZoneGeometry};
use crypto_scenario::cards::policy::EntryPriceRule;
use crypto_scenario::thesis::{AcceptanceDeath, RejectionDeath};

use super::hash::compute_section_hashes;
use super::policy_set::{ArmPolicySet, validate_policies};
use super::toml_subset::{RawValue, parse_tables};
use super::{AblationArm, AblationError, ArmValue, ArmVariant, ConfigKey, ValueKind, find_variant};

/// Upper bound of `mgmt.max_adds` (the `Layer` contract: PYRAMID layers 1 and 2).
const MAX_ADDS_CONTRACT: u32 = 2;

/// A loaded arm (or the baseline): policies and their per-section config hashes.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArmConfig {
    /// `None` = the §12 baseline, or a grid row (`super::grid`).
    pub variant: Option<&'static ArmVariant>,
    pub policies: ArmPolicySet,
    pub section_hashes: BTreeMap<String, Digest32>,
}

impl ArmConfig {
    /// The baseline (§12 initial values).
    pub fn baseline() -> Result<ArmConfig, AblationError> {
        let policies = ArmPolicySet::v3_initial();
        Ok(ArmConfig {
            variant: None,
            section_hashes: compute_section_hashes(&policies)?,
            policies,
        })
    }
}

fn value_error(key: ConfigKey, reason: &'static str) -> AblationError {
    AblationError::Value {
        path: key.path().to_string(),
        reason,
    }
}

fn read_rate(key: ConfigKey, text: &str, signed: bool) -> Result<Rate, AblationError> {
    if !signed && text.starts_with('-') {
        return Err(value_error(key, "negative rate"));
    }
    let e8 = parse_decimal_e8(text).map_err(|_| value_error(key, "not an exact e8 decimal"))?;
    i64::try_from(e8)
        .map(Rate)
        .map_err(|_| value_error(key, "rate out of range"))
}

fn read_count(key: ConfigKey, value: i64) -> Result<u32, AblationError> {
    u32::try_from(value).map_err(|_| value_error(key, "count out of range"))
}

/// Typed value of `key` from the file.
fn read_arm_value(key: ConfigKey, raw: &RawValue) -> Result<ArmValue, AblationError> {
    match (key.kind(), raw) {
        (ValueKind::Rate { signed }, RawValue::Str(text)) => {
            read_rate(key, text, signed).map(ArmValue::Rate)
        }
        (ValueKind::Count, RawValue::Int(value)) => read_count(key, *value).map(ArmValue::Count),
        (ValueKind::CountOrInfinite, RawValue::Int(value)) if *value >= 1 => {
            read_count(key, *value).map(ArmValue::Count)
        }
        (ValueKind::CountOrInfinite, RawValue::Str(text)) if text == "INF" => {
            Ok(ArmValue::Infinite)
        }
        (ValueKind::Bool, RawValue::Bool(value)) => Ok(ArmValue::Bool(*value)),
        (ValueKind::Choice(choices), RawValue::Str(text)) => choices
            .iter()
            .find(|choice| *choice == text)
            .map(|choice| ArmValue::Choice(choice))
            .ok_or_else(|| value_error(key, "not one of the listed choices")),
        _ => Err(value_error(key, "wrong value type for this key")),
    }
}

fn find_forbidden_prefix(path: &str) -> Option<&'static str> {
    path.split('.').find_map(|segment| {
        let normalized = segment.to_ascii_lowercase().replace('-', "_");
        FORBIDDEN_CONFIG_PREFIXES
            .into_iter()
            .find(|prefix| normalized.starts_with(prefix))
    })
}

fn read_header(
    tables: &BTreeMap<String, BTreeMap<String, RawValue>>,
) -> Result<(AblationArm, String), AblationError> {
    let header = tables.get("arm").ok_or(AblationError::ArmHeader)?;
    if header.len() != 2 {
        return Err(AblationError::ArmHeader);
    }
    let arm = match header.get("id") {
        Some(RawValue::Int(id)) => AblationArm::from_number(*id),
        _ => None,
    }
    .ok_or(AblationError::ArmHeader)?;
    match header.get("variant") {
        Some(RawValue::Str(name)) => Ok((arm, name.clone())),
        _ => Err(AblationError::ArmHeader),
    }
}

/// Parses an arm file and checks it against [`super::REGISTRY`], then applies and validates it.
pub fn load_arm_config(text: &str) -> Result<ArmConfig, AblationError> {
    let tables = parse_tables(text)?;
    let (arm, name) = read_header(&tables)?;
    let mut delta: BTreeMap<ConfigKey, ArmValue> = BTreeMap::new();
    for (table, entries) in tables.iter().filter(|(table, _)| table.as_str() != "arm") {
        for (key, raw) in entries {
            let path = format!("{table}.{key}");
            if let Some(prefix) = find_forbidden_prefix(&path) {
                return Err(AblationError::ForbiddenKey { path, prefix });
            }
            let config_key = ConfigKey::from_path(&path).ok_or(AblationError::UnknownKey(path))?;
            delta.insert(config_key, read_arm_value(config_key, raw)?);
        }
    }
    let not_registered = || AblationError::NotRegistered {
        arm,
        variant: name.clone(),
    };
    let variant = find_variant(arm, &name).ok_or_else(not_registered)?;
    let registered: BTreeMap<ConfigKey, ArmValue> = variant.delta.iter().copied().collect();
    if registered != delta {
        return Err(not_registered());
    }
    build_arm_config(variant)
}

/// Applies a registered variant to the baseline, validates and hashes it.
pub fn build_arm_config(variant: &'static ArmVariant) -> Result<ArmConfig, AblationError> {
    let mut config = build_delta_config(variant.delta, |rule| AblationError::Bounds {
        arm: variant.arm,
        variant: variant.name,
        rule,
    })?;
    config.variant = Some(variant);
    Ok(config)
}

/// Applies `delta` to the baseline, validates (a refusal becomes `bounds(rule)`) and hashes it.
pub fn build_delta_config(
    delta: &[(ConfigKey, ArmValue)],
    bounds: impl FnOnce(String) -> AblationError,
) -> Result<ArmConfig, AblationError> {
    let mut policies = ArmPolicySet::v3_initial();
    for (key, value) in delta {
        apply_value(&mut policies, *key, *value)?;
    }
    validate_policies(&policies).map_err(bounds)?;
    Ok(ArmConfig {
        variant: None,
        section_hashes: compute_section_hashes(&policies)?,
        policies,
    })
}

fn expect_rate(key: ConfigKey, value: ArmValue) -> Result<Rate, AblationError> {
    match value {
        ArmValue::Rate(rate) => Ok(rate),
        _ => Err(value_error(key, "expected a rate")),
    }
}

fn expect_count(key: ConfigKey, value: ArmValue) -> Result<u32, AblationError> {
    match value {
        ArmValue::Count(count) => Ok(count),
        _ => Err(value_error(key, "expected a count")),
    }
}

fn expect_choice(key: ConfigKey, value: ArmValue) -> Result<&'static str, AblationError> {
    match value {
        ArmValue::Choice(choice) => Ok(choice),
        _ => Err(value_error(key, "expected a choice")),
    }
}

fn expect_bool(key: ConfigKey, value: ArmValue) -> Result<bool, AblationError> {
    match value {
        ArmValue::Bool(flag) => Ok(flag),
        _ => Err(value_error(key, "expected a bool")),
    }
}

/// Writes one key into the struct that declares it.
fn apply_value(
    set: &mut ArmPolicySet,
    key: ConfigKey,
    value: ArmValue,
) -> Result<(), AblationError> {
    use ConfigKey as K;
    match key {
        K::MapLevelScope => {
            set.map.level_scope = match expect_choice(key, value)? {
                "H4_H1_ONLY" => LevelScope::H4H1Only,
                _ => LevelScope::D1AndAbove,
            };
        }
        K::CardRoomGate => set.scenario.room_gate = expect_bool(key, value)?,
        K::StageSplitScout => set.reservation.stage_split.scout = expect_rate(key, value)?,
        K::StageSplitConfirmation => {
            set.reservation.stage_split.confirmation = expect_rate(key, value)?;
        }
        K::StageSplitConviction => {
            set.reservation.stage_split.conviction = expect_rate(key, value)?;
        }
        K::MaxAdds => {
            let count = expect_count(key, value)?;
            if count > MAX_ADDS_CONTRACT {
                return Err(value_error(key, "mgmt.max_adds in [0, 2] (Layer contract)"));
            }
            set.reservation.max_adds =
                u8::try_from(count).map_err(|_| value_error(key, "count out of range"))?;
        }
        K::RunnerWith => set.scenario.runner_fraction.with = expect_rate(key, value)?,
        K::RunnerNeutral => set.scenario.runner_fraction.neutral = expect_rate(key, value)?,
        K::RunnerAgainst => set.scenario.runner_fraction.against = expect_rate(key, value)?,
        K::ManageTf => set.pending.manage_tf = expect_choice(key, value)?,
        K::RunnerRule => {
            let choice = expect_choice(key, value)?;
            set.pending.runner_lower_tf_trail = choice == "LOWER_TF_TRAIL";
            match choice {
                "A" => set.management.runner_rule = RunnerRule::A,
                "B" => set.management.runner_rule = RunnerRule::B,
                "C" => set.management.runner_rule = RunnerRule::C,
                _ => {}
            }
        }
        K::RejectionThesis => {
            set.thesis.rejection = match expect_choice(key, value)? {
                "ONE_BAR" => RejectionDeath::OneBar,
                _ => RejectionDeath::AcceptAgainst,
            };
        }
        K::AcceptanceThesis => {
            set.thesis.acceptance = match expect_choice(key, value)? {
                "MID_ONE_CLOSE" => AcceptanceDeath::MidOneClose,
                _ => AcceptanceDeath::FlippedZoneTwoCloses,
            };
        }
        K::PegCap => set.scenario.peg_cap_k = expect_rate(key, value)?,
        K::PegRule => set.pending.peg_rule = expect_choice(key, value)?,
        K::RunnerTrailTf => {
            set.management.runner_trail_tf = match expect_choice(key, value)? {
                "M15" => RunnerTrailTf::M15,
                _ => RunnerTrailTf::Stf,
            };
        }
        K::EntryPrice => {
            set.scenario.entry_price = match expect_choice(key, value)? {
                "TRIGGER_CLOSE" => EntryPriceRule::TriggerClose,
                _ => EntryPriceRule::ZoneCap,
            };
        }
        K::RDenominator => {
            set.sizing.r_denominator = match expect_choice(key, value)? {
                "I" => RDenominator::Thesis,
                _ => RDenominator::Emergency,
            };
        }
        K::NearReject => set.management.near_reject.enabled = expect_bool(key, value)?,
        K::FatigueTauMax => {
            set.map.fatigue_tau_max = match value {
                ArmValue::Infinite => None,
                other => Some(expect_count(key, other)?),
            };
        }
        K::ChurnWindowBars => {
            let min_crossings = match set.map.churn {
                ChurnRule::On { min_crossings, .. } => min_crossings,
                ChurnRule::Off => 0,
            };
            set.map.churn = ChurnRule::On {
                window_bars: expect_count(key, value)?,
                min_crossings,
            };
        }
        K::ChurnMinCrossings => {
            let window_bars = match set.map.churn {
                ChurnRule::On { window_bars, .. } => window_bars,
                ChurnRule::Off => 0,
            };
            set.map.churn = ChurnRule::On {
                window_bars,
                min_crossings: expect_count(key, value)?,
            };
        }
        K::SingleHtfPivot => {
            set.map.single_htf_pivot_blocking = match expect_choice(key, value)? {
                "MAJOR_ONLY" => SingleHtfPivotBlocking::MajorOnly,
                _ => SingleHtfPivotBlocking::Strict,
            };
        }
        K::TpOffset => set.management.tp_offset_a = expect_rate(key, value)?,
        K::TpOffsetWidth => set.management.tp_offset_width = Some(expect_rate(key, value)?),
        K::ZoneGeometry => {
            set.map.zone_geometry = match expect_choice(key, value)? {
                "RAW_WIDTH_UNCERTAINTY" => ZoneGeometry::MapRaw,
                _ => ZoneGeometry::StfProjection,
            };
        }
        K::EpsUncertaintyC => set.lsm.eps_uncertainty_c = expect_rate(key, value)?,
        K::R7Action => {
            set.management.htf_reversal = match expect_choice(key, value)? {
                "EXIT" => HtfReversalAction::Exit,
                _ => HtfReversalAction::Degrade,
            };
        }
        K::RangeRejectionRank => {
            set.scenario.range_rejection_rank = match expect_choice(key, value)? {
                "SECONDARY" => Rank::Secondary,
                _ => Rank::Primary,
            };
        }
        K::ContextFunding => set.context.funding = expect_bool(key, value)?,
        K::ContextProviders => set.context.providers = expect_bool(key, value)?,
        K::ContextMicro => set.context.micro = expect_bool(key, value)?,
        K::ContextLiquidation => set.context.liquidation = expect_bool(key, value)?,
        K::ContextEventWindow => set.context.event_window = expect_bool(key, value)?,
        K::ContextMacroRegime => set.context.macro_regime = expect_bool(key, value)?,
        K::ContextMacroSurprise => set.context.macro_surprise = expect_bool(key, value)?,
        K::ContextText => set.context.text_layer = expect_bool(key, value)?,
        K::ContextOptions => set.context.options_context = expect_bool(key, value)?,
        K::ContextCrossVenue => set.context.cross_venue_context = expect_bool(key, value)?,
        K::ContextSentiment => set.context.sentiment = expect_bool(key, value)?,
        K::ContextLiquidity => set.context.liquidity = expect_bool(key, value)?,
        K::ContextCot => set.context.cot = expect_bool(key, value)?,
        K::ContextOiAggregate => set.context.oi_aggregate = expect_bool(key, value)?,
        // R07-a numeric axes (PARAM-00 rows; `super::grid`).
        K::RoomMinRWith => set.scenario.room_min_r.with = expect_rate(key, value)?,
        K::RoomMinRNeutral => set.scenario.room_min_r.neutral = expect_rate(key, value)?,
        K::RoomMinRAgainst => set.scenario.room_min_r.against = expect_rate(key, value)?,
        K::EmergencyM => set.scenario.emergency_m = expect_rate(key, value)?,
        K::MapCoreCap => set.map.core_cap = expect_rate(key, value)?,
        K::MapLink => set.map.link = expect_rate(key, value)?,
        K::KTrail => set.entry.k_trail = expect_count(key, value)?,
        K::HorizonH1 => set.checkpoint.horizon_bars.h1 = expect_count(key, value)?,
        K::HorizonH4 => set.checkpoint.horizon_bars.h4 = expect_count(key, value)?,
        K::CostBudgetR => set.reservation.cost_budget_r = expect_rate(key, value)?,
        K::LsmEpsK => set.lsm.eps_k = expect_rate(key, value)?,
        K::LsmNArm => set.lsm.n_arm = expect_rate(key, value)?,
    }
    Ok(())
}
