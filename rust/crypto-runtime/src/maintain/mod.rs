//! `crypto-runtime maintain --plan`: read-only storage plan (ARCHITECTURE.md §3-2 · §3-3 · §3-7);
//! `maintain --once` ([`once`]) runs the maintenance on top of it.
//!
//! Loads and validates `config/v3/storage_policy.toml`, compares it with the ARCHITECTURE.md §3-2
//! table (id, name, consumer present, class) and the §3-3 registry routes, measures the bytes on
//! disk per row and per zone (archive-tier copies count in their origin row's zone, §3-2 row s
//! "원 구역에 합산") and the bytes under `data/` that no row covers, and ends with the summary line
//! `unbounded=<n> unowned=<n> no_consumer=<n> arch_mismatch=<n> overrides=<n> exempt=<n>
//! unattributed_bytes=<n>`. The plan is clean only when the first four counts and every other
//! policy defect are 0; `overrides` (class differences explained by `arch_override` that keep or
//! tighten the source-removal rule — a loosening override counts in `arch_mismatch`), `exempt`
//! (BUILD_ARTIFACT rows without a reader, exempt from the consumer rule) and `unattributed_bytes`
//! (legacy Arm A bytes stay under `data/` until ARCHITECTURE.md §3-9 LG7) are information only.
//! [`plan_json::build_plan_json`] renders the same plan as JSON (`--json`).
pub mod arch_table;
pub mod disk_usage;
pub mod once;
pub mod plan_json;

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::path::Path;

use crypto_store::retention::{
    CapSpec, PolicyDefect, RetentionClass, StoragePolicy, ZoneSpec, load_storage_policy,
    validate_storage_policy,
};

use crate::error::StorageCommandError;
use arch_table::{ArchMismatch, ArchOverride, evaluate_arch_mismatches, load_arch_store_rows};
use disk_usage::{ArchiveUsage, StoreUsage, UnattributedUsage, compute_disk_usage};

/// Defect codes counted in the summary line (the rest are listed and also fail the plan).
const SUMMARY_DEFECT_CODES: [&str; 3] = ["unbounded", "unowned", "no_consumer"];

/// One actual storage census, shared by native ingest and its read-only projection.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WatermarkSample {
    pub at: crypto_domain::num::Ts,
    pub watermark: crypto_store::ledger::Watermark,
    /// Why the step holds (`census_failed: ...` for a failed census).
    pub reasons: Vec<String>,
    pub free_bytes: Option<u64>,
    pub budget_used: u64,
    pub budget_total: u64,
}

/// Resource clocks remain separate from the confirmed native decision cut.
#[derive(Debug, Clone)]
pub(crate) struct StorageObservation {
    pub sample: WatermarkSample,
    pub zone_as_of: Option<crypto_domain::num::Ts>,
    pub free_observed_at: Option<crypto_domain::num::Ts>,
    pub zone_every_us: i64,
    pub free_every_us: i64,
}

/// Size state of one row against its own cap (zone totals are in [`ZonePlan`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RowStatus {
    Ok,
    OverAlarm,
    OverCap,
}

impl RowStatus {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Ok => "ok",
            Self::OverAlarm => "over_alarm",
            Self::OverCap => "over_cap",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RowPlan {
    pub id: String,
    pub name: String,
    pub class: RetentionClass,
    pub zone: Option<String>,
    pub cap: CapSpec,
    pub usage: StoreUsage,
    pub status: RowStatus,
}

/// Archive-tier bytes of one origin row, counted in the origin row's zone.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArchiveShare {
    pub origin: String,
    /// Zone of the origin row; `None` = the origin row counts outside B_v3.
    pub zone: Option<String>,
    pub bytes: u64,
    /// The origin's copies hold a link: `bytes` is a lower bound.
    pub partial: bool,
}

/// One archive-tier row (row s) split by origin row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArchivePlan {
    pub store_id: String,
    pub prefix: String,
    pub shares: Vec<ArchiveShare>,
    /// Entries outside the archive layout (also in [`Plan::unattributed`]).
    pub legacy: Vec<(String, u64)>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ZonePlan {
    pub id: String,
    pub name: String,
    pub cap: u64,
    /// Member rows plus archive shares.
    pub used: u64,
    /// Part of `used` that is archive-tier copies of member rows.
    pub archive_bytes: u64,
    /// Row ids counted in this zone; archive shares as `<archive row>:<origin>`.
    pub stores: Vec<String>,
    /// Some counted row or share has an unmeasured location, so `used` is a lower bound.
    pub partial: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Plan {
    pub policy_id: String,
    pub budget_total: u64,
    pub rows: Vec<RowPlan>,
    pub zones: Vec<ZonePlan>,
    pub archives: Vec<ArchivePlan>,
    pub unattributed: UnattributedUsage,
    pub defects: Vec<PolicyDefect>,
    pub arch_mismatches: Vec<ArchMismatch>,
    pub arch_overrides: Vec<ArchOverride>,
    /// Rows exempt from the consumer rule (BUILD_ARTIFACT without a reader), policy order.
    pub consumer_exempt: Vec<String>,
}

/// The counters of the summary line: four defect counts, then three information values.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PlanSummary {
    pub unbounded: usize,
    pub unowned: usize,
    pub no_consumer: usize,
    pub arch_mismatch: usize,
    pub overrides: usize,
    pub exempt: usize,
    pub unattributed_bytes: u64,
}

impl fmt::Display for PlanSummary {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "unbounded={} unowned={} no_consumer={} arch_mismatch={} overrides={} exempt={} unattributed_bytes={}",
            self.unbounded,
            self.unowned,
            self.no_consumer,
            self.arch_mismatch,
            self.overrides,
            self.exempt,
            self.unattributed_bytes
        )
    }
}

/// B_v3 total over the zones: bytes used and whether some zone is only a lower bound.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BudgetUsage {
    pub used: u64,
    pub partial: bool,
}

impl Plan {
    pub fn summary(&self) -> PlanSummary {
        let count = |code: &str| {
            self.defects
                .iter()
                .filter(|d| d.kind.code() == code)
                .count()
        };
        PlanSummary {
            unbounded: count("unbounded"),
            unowned: count("unowned"),
            no_consumer: count("no_consumer"),
            arch_mismatch: self.arch_mismatches.len(),
            overrides: self.arch_overrides.len(),
            exempt: self.consumer_exempt.len(),
            unattributed_bytes: self.unattributed.bytes,
        }
    }

    /// Sum of the zones' used bytes against `budget_total`.
    pub fn budget_usage(&self) -> BudgetUsage {
        BudgetUsage {
            used: self
                .zones
                .iter()
                .fold(0u64, |sum, zone| sum.saturating_add(zone.used)),
            partial: self.zones.iter().any(|zone| zone.partial),
        }
    }

    /// Defects outside the summary line (undefined_zone, zone_sum_mismatch, duplicate_id,
    /// invalid_value).
    pub fn other_defects(&self) -> impl Iterator<Item = &PolicyDefect> {
        self.defects
            .iter()
            .filter(|d| !SUMMARY_DEFECT_CODES.contains(&d.kind.code()))
    }

    /// Exit 0 condition: no defect of any kind and no ARCH mismatch (overrides and unattributed
    /// bytes do not count).
    pub fn is_clean(&self) -> bool {
        self.defects.is_empty() && self.arch_mismatches.is_empty()
    }
}

/// Builds the plan. Relative locations are measured under `repo_root` (read-only).
pub fn build_plan(
    policy_path: &Path,
    arch_path: &Path,
    repo_root: &Path,
) -> Result<Plan, StorageCommandError> {
    build_policy_plan(&load_storage_policy(policy_path)?, arch_path, repo_root)
}

/// [`build_plan`] of an already loaded policy.
pub fn build_policy_plan(
    policy: &StoragePolicy,
    arch_path: &Path,
    repo_root: &Path,
) -> Result<Plan, StorageCommandError> {
    let defects = validate_storage_policy(policy);
    let arch_rows = load_arch_store_rows(arch_path)?;
    let comparison = evaluate_arch_mismatches(policy, &arch_rows);
    let usage = compute_disk_usage(&policy.stores, repo_root)?;
    let rows: Vec<RowPlan> = policy
        .stores
        .iter()
        .zip(usage.stores)
        .map(|(store, usage)| RowPlan {
            status: evaluate_row_status(&store.cap, usage.bytes),
            id: store.id.clone(),
            name: store.name.clone(),
            class: store.class,
            zone: store.zone.clone(),
            cap: store.cap.clone(),
            usage,
        })
        .collect();
    let row_zones: BTreeMap<&str, Option<&str>> = policy
        .stores
        .iter()
        .map(|store| (store.id.as_str(), store.zone.as_deref()))
        .collect();
    let archives: Vec<ArchivePlan> = usage
        .archives
        .into_iter()
        .map(|archive| build_archive_plan(archive, &row_zones))
        .collect();
    let zones = policy
        .zones
        .iter()
        .map(|zone| build_zone_plan(zone, &rows, &archives))
        .collect();
    Ok(Plan {
        policy_id: policy.policy_id.clone(),
        budget_total: policy.budget_total.0,
        rows,
        zones,
        archives,
        unattributed: usage.unattributed,
        defects,
        arch_mismatches: comparison.mismatches,
        arch_overrides: comparison.overrides,
        consumer_exempt: policy
            .stores
            .iter()
            .filter(|store| store.is_consumer_exempt())
            .map(|store| store.id.clone())
            .collect(),
    })
}

/// One share per origin row with bytes or a link, zone = the origin row's zone.
fn build_archive_plan(
    archive: ArchiveUsage,
    row_zones: &BTreeMap<&str, Option<&str>>,
) -> ArchivePlan {
    let origins: BTreeSet<&String> = archive
        .origins
        .keys()
        .chain(&archive.partial_origins)
        .collect();
    let shares: Vec<ArchiveShare> = origins
        .into_iter()
        .map(|origin| ArchiveShare {
            origin: origin.clone(),
            zone: row_zones
                .get(origin.as_str())
                .copied()
                .flatten()
                .map(str::to_string),
            bytes: archive.origins.get(origin).copied().unwrap_or(0),
            partial: archive.partial_origins.contains(origin),
        })
        .collect();
    ArchivePlan {
        store_id: archive.store_id,
        prefix: archive.prefix,
        shares,
        legacy: archive.legacy,
    }
}

fn build_zone_plan(zone: &ZoneSpec, rows: &[RowPlan], archives: &[ArchivePlan]) -> ZonePlan {
    let in_zone = |row_zone: &Option<String>| row_zone.as_deref() == Some(zone.id.as_str());
    let members: Vec<&RowPlan> = rows.iter().filter(|row| in_zone(&row.zone)).collect();
    let shares: Vec<(&ArchivePlan, &ArchiveShare)> = archives
        .iter()
        .flat_map(|archive| {
            archive
                .shares
                .iter()
                .filter(|share| in_zone(&share.zone))
                .map(move |share| (archive, share))
        })
        .collect();
    let row_bytes = members
        .iter()
        .fold(0u64, |sum, row| sum.saturating_add(row.usage.bytes));
    let archive_bytes = shares
        .iter()
        .fold(0u64, |sum, (_, share)| sum.saturating_add(share.bytes));
    let mut stores: Vec<String> = members.iter().map(|row| row.id.clone()).collect();
    stores.extend(
        shares
            .iter()
            .map(|(archive, share)| format!("{}:{}", archive.store_id, share.origin)),
    );
    ZonePlan {
        id: zone.id.clone(),
        name: zone.name.clone(),
        cap: zone.cap.0,
        used: row_bytes.saturating_add(archive_bytes),
        archive_bytes,
        stores,
        partial: members.iter().any(|row| !row.usage.unmeasured.is_empty())
            || shares.iter().any(|(_, share)| share.partial),
    }
}

fn evaluate_row_status(cap: &CapSpec, bytes: u64) -> RowStatus {
    if cap.bytes.is_some_and(|limit| bytes > limit.0) {
        RowStatus::OverCap
    } else if cap.alarm.is_some_and(|alarm| bytes > alarm.0) {
        RowStatus::OverAlarm
    } else {
        RowStatus::Ok
    }
}

/// Human report: row table, zone table, archive shares, unattributed bytes, defect / mismatch /
/// override / exempt lines, summary line last.
pub fn build_plan_report(plan: &Plan) -> String {
    let mut out = String::new();
    let mut write_row = |line: String| {
        out.push_str(&line);
        out.push('\n');
    };
    write_row(format!("storage plan {}", plan.policy_id));
    write_row("| id | name | class | zone | bytes | cap | status | not measured |".to_string());
    write_row("|---|---|---|---|---|---|---|---|".to_string());
    for row in &plan.rows {
        write_row(format!(
            "| {} | {} | {} | {} | {} | {} | {} | {} |",
            row.id,
            row.name,
            row.class.as_str(),
            row.zone.as_deref().unwrap_or("-"),
            build_size_text(row.usage.bytes),
            build_cap_text(&row.cap),
            row.status.as_str(),
            build_unmeasured_text(&row.usage),
        ));
    }
    write_row(String::new());
    write_row("| zone | cap | used | used% | status | archive | rows | name |".to_string());
    write_row("|---|---|---|---|---|---|---|---|".to_string());
    for zone in &plan.zones {
        write_row(format!(
            "| {} | {} | {} | {} | {} | {} | {} | {} |",
            zone.id,
            build_size_text(zone.cap),
            build_size_text(zone.used),
            build_percent_text(zone.used, zone.cap),
            build_usage_status(zone.used, zone.cap, zone.partial),
            build_size_text(zone.archive_bytes),
            zone.stores.join(","),
            zone.name,
        ));
    }
    let budget = plan.budget_usage();
    write_row(format!(
        "| B_v3 | {} | {} | {} | {} | - | - | budget_total |",
        build_size_text(plan.budget_total),
        build_size_text(budget.used),
        build_percent_text(budget.used, plan.budget_total),
        build_usage_status(budget.used, plan.budget_total, budget.partial),
    ));
    write_row(String::new());
    for archive in &plan.archives {
        write_row(build_archive_text(archive));
    }
    for (path, bytes) in &plan.unattributed.entries {
        write_row(format!("unattributed {path} {}", build_size_text(*bytes)));
    }
    for link in &plan.unattributed.links {
        write_row(format!("unattributed {link} (link, not measured)"));
    }
    for defect in &plan.defects {
        write_row(format!("defect {defect}"));
    }
    for mismatch in &plan.arch_mismatches {
        write_row(format!("arch_mismatch {mismatch}"));
    }
    for arch_override in &plan.arch_overrides {
        write_row(format!("arch_override {arch_override}"));
    }
    for id in &plan.consumer_exempt {
        write_row(format!(
            "exempt store {id}: BUILD_ARTIFACT without reader (consumer rule exempt)"
        ));
    }
    let other = plan.other_defects().count();
    if other > 0 {
        write_row(format!("other_defects={other}"));
    }
    write_row(plan.summary().to_string());
    out
}

/// `archive s data/archive: e 17B -> Z5, d 3B -> no zone (partial); legacy 1.00KB (unattributed)`.
fn build_archive_text(archive: &ArchivePlan) -> String {
    let shares: Vec<String> = archive
        .shares
        .iter()
        .map(|share| {
            format!(
                "{} {} -> {}{}",
                share.origin,
                build_size_text(share.bytes),
                share.zone.as_deref().unwrap_or("no zone"),
                if share.partial { " (partial)" } else { "" }
            )
        })
        .collect();
    let legacy = archive
        .legacy
        .iter()
        .fold(0u64, |sum, (_, bytes)| sum.saturating_add(*bytes));
    format!(
        "archive {} {}: {}; legacy {} (unattributed)",
        archive.store_id,
        archive.prefix,
        if shares.is_empty() {
            "no copies".to_string()
        } else {
            shares.join(", ")
        },
        build_size_text(legacy)
    )
}

/// `over_cap` beats `partial` (a lower bound already over the cap), else `ok`.
pub fn build_usage_status(used: u64, cap: u64, partial: bool) -> &'static str {
    match (used > cap, partial) {
        (true, _) => "over_cap",
        (false, true) => "partial",
        (false, false) => "ok",
    }
}

fn build_cap_text(cap: &CapSpec) -> String {
    let mut parts = Vec::new();
    if let Some(bytes) = cap.bytes {
        parts.push(format!("max {}", build_size_text(bytes.0)));
    }
    if let Some(alarm) = cap.alarm {
        parts.push(format!("alarm {}", build_size_text(alarm.0)));
    }
    if let Some(zone) = &cap.zone {
        parts.push(format!("zone {zone}"));
    }
    if parts.is_empty() {
        "-".to_string()
    } else {
        parts.join(", ")
    }
}

fn build_unmeasured_text(usage: &StoreUsage) -> String {
    let mut parts: Vec<String> = usage
        .unmeasured
        .iter()
        .map(|(location, reason)| format!("{location} ({})", reason.as_str()))
        .collect();
    parts.extend(
        usage
            .shared
            .iter()
            .map(|(location, owner)| format!("{location} (counted in {owner})")),
    );
    if parts.is_empty() {
        "-".to_string()
    } else {
        parts.join("; ")
    }
}

/// `1536` → `1.50KB` (binary units, two truncated decimals, integer arithmetic).
pub fn build_size_text(bytes: u64) -> String {
    const UNITS: [(&str, u64); 4] = [
        ("TB", 1 << 40),
        ("GB", 1 << 30),
        ("MB", 1 << 20),
        ("KB", 1 << 10),
    ];
    for (name, unit) in UNITS {
        if bytes >= unit {
            let whole = bytes / unit;
            let hundredths = u128::from(bytes % unit) * 100 / u128::from(unit);
            return format!("{whole}.{hundredths:02}{name}");
        }
    }
    format!("{bytes}B")
}

fn build_percent_text(used: u64, cap: u64) -> String {
    if cap == 0 {
        return "-".to_string();
    }
    let tenths = u128::from(used) * 1000 / u128::from(cap);
    format!("{}.{}%", tenths / 10, tenths % 10)
}
