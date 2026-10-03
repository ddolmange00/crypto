//! Per-section config hash of an arm's effective values (ARCHITECTURE §5-6 "config_hash = 파싱
//! 값의 섹션별 정준 해시"). The projection reads the policy structs, so no default value is declared
//! twice; an unset optional value is written `OWNER_DEFAULT`. Pure.
use std::collections::BTreeMap;

use serde::Serialize;

use crypto_campaign::manage::RunnerTrailTf;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::{E8, Rate};
use crypto_map::policy::{ChurnRule, ZoneGeometry};
use crypto_scenario::cards::policy::EntryPriceRule;

use super::AblationError;
use super::policy_set::ArmPolicySet;

/// Hash tag of one config section (ARCHITECTURE §5-6 tag form).
pub const ARM_CONFIG_SECTION_TAG: &str = "crypto.v3.AblationConfigSection.v1";

/// `0.35000000`-style exact text of a rate.
pub(super) fn format_rate(rate: Rate) -> String {
    let sign = if rate.0 < 0 { "-" } else { "" };
    let magnitude = rate.0.unsigned_abs();
    let unit = E8.unsigned_abs();
    format!("{sign}{}.{:08}", magnitude / unit, magnitude % unit)
}

#[derive(Serialize)]
struct SectionRepr<'a> {
    section: &'a str,
    values: &'a BTreeMap<&'static str, String>,
}

/// Effective values of every registry key, by section (the hashed projection).
pub fn project_sections(
    set: &ArmPolicySet,
) -> BTreeMap<&'static str, BTreeMap<&'static str, String>> {
    let p = &set.pending;
    let split = set.reservation.stage_split;
    let runner = set.scenario.runner_fraction;
    let optional = |value: Option<String>| value.unwrap_or_else(|| "OWNER_DEFAULT".to_string());
    let churn = match set.map.churn {
        ChurnRule::Off => "OFF".to_string(),
        ChurnRule::On {
            window_bars,
            min_crossings,
        } => format!("{window_bars}/{min_crossings}"),
    };
    let room = set.scenario.room_min_r;
    let horizon = set.checkpoint.horizon_bars;
    let rows: Vec<(&'static str, &'static str, String)> = vec![
        ("card", "room_gate", set.scenario.room_gate.to_string()),
        ("card", "room_min_r.with", format_rate(room.with)),
        ("card", "room_min_r.neutral", format_rate(room.neutral)),
        ("card", "room_min_r.against", format_rate(room.against)),
        (
            "campaign",
            "cost_budget_r",
            format_rate(set.reservation.cost_budget_r),
        ),
        ("lsm", "eps_k", format_rate(set.lsm.eps_k)),
        ("lsm", "n_arm", format_rate(set.lsm.n_arm)),
        ("map", "core_cap", format_rate(set.map.core_cap)),
        ("map", "link", format_rate(set.map.link)),
        ("mgmt", "emergency_m", format_rate(set.scenario.emergency_m)),
        ("mgmt", "k_trail", set.entry.k_trail.to_string()),
        ("mgmt", "horizon_bars.h1", horizon.h1.to_string()),
        ("mgmt", "horizon_bars.h4", horizon.h4.to_string()),
        ("context", "funding", set.context.funding.to_string()),
        ("context", "providers", set.context.providers.to_string()),
        ("context", "micro", set.context.micro.to_string()),
        (
            "context",
            "liquidation",
            set.context.liquidation.to_string(),
        ),
        (
            "context",
            "event_window",
            set.context.event_window.to_string(),
        ),
        (
            "context",
            "macro_regime",
            set.context.macro_regime.to_string(),
        ),
        (
            "context",
            "macro_surprise",
            set.context.macro_surprise.to_string(),
        ),
        ("context", "text_layer", set.context.text_layer.to_string()),
        (
            "context",
            "options",
            set.context.options_context.to_string(),
        ),
        (
            "context",
            "cross_venue",
            set.context.cross_venue_context.to_string(),
        ),
        ("card", "stage_split.scout", format_rate(split.scout)),
        (
            "card",
            "stage_split.confirmation",
            format_rate(split.confirmation),
        ),
        (
            "card",
            "stage_split.conviction",
            format_rate(split.conviction),
        ),
        ("exec", "peg_cap", format_rate(set.scenario.peg_cap_k)),
        ("exec", "peg_rule", p.peg_rule.to_string()),
        (
            "lsm",
            "eps_uncertainty_c",
            optional(
                Some(set.lsm.eps_uncertainty_c)
                    .filter(|c| c.0 != 0)
                    .map(format_rate),
            ),
        ),
        ("map", "level_scope", format!("{:?}", set.map.level_scope)),
        (
            "map",
            "fatigue_tau_max",
            set.map
                .fatigue_tau_max
                .map_or_else(|| "INF".to_string(), |bars| bars.to_string()),
        ),
        ("map", "churn", churn),
        (
            "map",
            "single_htf_pivot_blocking",
            format!("{:?}", set.map.single_htf_pivot_blocking),
        ),
        (
            "map",
            "zone_geometry",
            match set.map.zone_geometry {
                ZoneGeometry::StfProjection => "STF_PROJECTION",
                ZoneGeometry::MapRaw => "RAW_WIDTH_UNCERTAINTY",
            }
            .to_string(),
        ),
        ("mgmt", "max_adds", set.reservation.max_adds.to_string()),
        ("mgmt", "runner_fraction.with", format_rate(runner.with)),
        (
            "mgmt",
            "runner_fraction.neutral",
            format_rate(runner.neutral),
        ),
        (
            "mgmt",
            "runner_fraction.against",
            format_rate(runner.against),
        ),
        (
            "mgmt",
            "near_reject.enabled",
            set.management.near_reject.enabled.to_string(),
        ),
        ("mgmt", "tp_offset", format_rate(set.management.tp_offset_a)),
        (
            "mgmt",
            "tp_offset_width",
            optional(set.management.tp_offset_width.map(format_rate)),
        ),
        ("mgmt", "manage_tf", p.manage_tf.to_string()),
        (
            "mgmt",
            "runner_rule",
            format!("{:?}", set.management.runner_rule),
        ),
        (
            "mgmt",
            "runner_lower_tf_trail",
            p.runner_lower_tf_trail.to_string(),
        ),
        (
            "mgmt",
            "r7_action",
            format!("{:?}", set.management.htf_reversal),
        ),
        (
            "rank",
            "range_rejection",
            format!("{:?}", set.scenario.range_rejection_rank),
        ),
        (
            "risk",
            "r_denominator",
            format!("{:?}", set.sizing.r_denominator),
        ),
        ("thesis", "rejection", format!("{:?}", set.thesis.rejection)),
        (
            "thesis",
            "acceptance",
            format!("{:?}", set.thesis.acceptance),
        ),
    ];
    let mut rows = rows;
    // Default-OFF I47 keys enter the projection only when enabled: frozen base hashes stay intact.
    for (key, on) in [
        ("sentiment", set.context.sentiment),
        ("liquidity", set.context.liquidity),
        ("cot", set.context.cot),
        ("oi_aggregate", set.context.oi_aggregate),
    ] {
        if on {
            rows.push(("context", key, on.to_string()));
        }
    }
    // Hypothesis keys (`super::hypothesis`) join the projection only off their default, so every
    // frozen R07-a row keeps its registered hash.
    if set.scenario.entry_price != EntryPriceRule::ZoneCap {
        let rule = match set.scenario.entry_price {
            EntryPriceRule::ZoneCap => "ZONE_CAP",
            EntryPriceRule::TriggerClose => "TRIGGER_CLOSE",
        };
        rows.push(("exec", "entry_price", rule.to_string()));
    }
    if set.management.runner_trail_tf != RunnerTrailTf::Stf {
        rows.push(("mgmt", "runner_trail_tf", "M15".to_string()));
    }
    let mut sections: BTreeMap<&'static str, BTreeMap<&'static str, String>> = BTreeMap::new();
    for (section, key, value) in rows {
        sections.entry(section).or_default().insert(key, value);
    }
    sections
}

pub(super) fn compute_section_hashes(
    set: &ArmPolicySet,
) -> Result<BTreeMap<String, Digest32>, AblationError> {
    project_sections(set)
        .iter()
        .map(|(section, values)| {
            canonical_digest(ARM_CONFIG_SECTION_TAG, &SectionRepr { section, values })
                .map(|digest| (section.to_string(), digest))
                .map_err(|error| AblationError::Hash(error.to_string()))
        })
        .collect()
}
