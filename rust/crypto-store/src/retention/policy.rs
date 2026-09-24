//! Machine-readable storage contract `config/v3/storage_policy.toml` (ARCHITECTURE.md §3-2 rows
//! a~y, §3-5 classes, §3-7 zones Z1~Z12 · watermarks W0~W5 · census · start gate; PLAN I20-b
//! C10-05).
//!
//! Schema `crypto.v3.storage_policy.v1` (every table denies unknown keys, TOML floats are
//! rejected anywhere — use integers or decimal strings, ARCHITECTURE.md §5-6):
//!
//! ```toml
//! schema_version = "crypto.v3.storage_policy.v1"
//! policy_id = "storage-policy-v1"
//! budget_total = "76.5GB"             # must equal the sum of zone caps
//!
//! [gate]                              # C10-04 start gate
//! min_free = "115GB"
//! min_runway_days = 30
//! sample_count = 3
//! min_sample_interval_hours = 48
//! max_consecutive_delta = "20GB"      # larger jump between samples = unstable = FAIL
//!
//! [preflight]                         # C20-12 per-job StorageBudget
//! min_free = "10GB"
//! write_multiplier = "1.5"            # decimal string, stored in thousandths
//!
//! [census]                            # maintenance census cadence (§3-7 · §4-2)
//! free_space_interval = "30s"         # volume free bytes (one system call)
//! zone_bytes_interval = "5m"          # bytes per zone (a directory walk)
//!
//! [[zone]]
//! id = "Z1"
//! name = "lake H1 bars, rollups, mark, funding, OI, macro, catalog"
//! cap = "10GB"
//!
//! [[watermark]]
//! id = "W1"
//! budget_used_pct_at_least = 80       # optional
//! free_below = "50GB"                 # optional
//! runway_days_below = 14              # optional
//! on_write_failure = false            # true only for W5 (ENOSPC)
//! actions = ["alarm", "maintenance_now", "no_new_evaluation_window"]
//! trading_effect = "none"
//!
//! [[store]]
//! id = "a"
//! name = "ledger"
//! path = "data/runtime_v3/ledger.sqlite3"
//! format = "sqlite_wal"
//! writer = "runtime ledger task (crypto-store::ledger::writer)"  # blank or "—"/"-"/"–" = unowned
//! readers = ["runtime", "audit (read-only)"]  # all blank or dashes = no_consumer, except a
//!                                     # BUILD_ARTIFACT row (exempt: cleaned by its own tool)
//! class = "SOR_PERMANENT"
//! source_role = "original"            # optional, default; "staging_export" = the row's files are
//!                                     # re-exportable copies (SourceRole::StagingExport)
//! arch_override = "..."               # optional: why `class` is not named in the ARCH §3-2
//!                                     # class cell (maintain --plan counts it as an override)
//! active_ttl = "permanent"            # | "lru" | { duration = "30d" } | { generations = 2 }
//!                                     # | { lifecycle = "job lifetime" }
//! cap = { alarm = "1GB", zone = "Z5" } # bytes and/or zone bound the row; alarm alone = unbounded
//! zone = "Z5"                         # budget zone the bytes count against (omit = outside B_v3);
//!                                     # cap.zone, when present, must equal it
//! on_expiry = "..."
//! on_cap = "..."
//! tests = ["T116", "T117", "T121"]
//! ```
//!
//! Units: byte sizes `B`, `KB`, `MB`, `GB`, `TB` are binary multiples (1KB = 1024 B,
//! 1GB = 1024^3 B); a decimal fraction is allowed when the result is a whole number of bytes
//! (`"76.5GB"`). Durations: `s`, `m` (minutes), `h`, `d`, positive integers only (`"30d"`).
use std::collections::BTreeSet;
use std::fmt;
use std::path::Path;

use serde::{Deserialize, Serialize};

use super::error::RetentionError;
use super::units::{ByteSize, DecimalMilli, DurationMs};

/// Value of the required top-level `schema_version` key.
pub const STORAGE_POLICY_SCHEMA: &str = "crypto.v3.storage_policy.v1";

/// Retention classes (ARCHITECTURE.md §3-5).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum RetentionClass {
    SorPermanent,
    RollupPermanent,
    RawRolling,
    EventSlice,
    EvaluationWindow,
    DerivedRebuildable,
    Ephemeral,
    BuildArtifact,
}

/// Role of an archive job's source files (ARCHITECTURE.md §3-2 rows x·y).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SourceRole {
    /// The store's own data: unlinked only as the class allows ([`SourceRemovalRule`]).
    #[default]
    Original,
    /// A copy that can be exported again from its original (Arm A SQLite → staging `.arrows`):
    /// unlinked after the 3-way match and the reader grace whatever the class, while the archive
    /// copy keeps the class. Its files lie inside the archive root, outside the archive layout.
    StagingExport,
}

impl SourceRole {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Original => "original",
            Self::StagingExport => "staging_export",
        }
    }
}

/// When an archived source may be unlinked (ARCHITECTURE.md §3-5 · §3-6 ⑥).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SourceRemovalRule {
    /// Unlink after the archive copy verified and the reader grace elapsed.
    AfterGrace,
    /// Keep until a COLD copy is hash-verified; while the COLD tier is undesignated (B7, OWN-G)
    /// the local original stays read-only forever.
    RequiresColdCopy,
    /// Evaluation windows are demoted to RAW_ROLLING first (`RetentionApplied`), never removed.
    RetainedUntilDemoted,
    /// Build artifacts are cleaned by their own tool, never archived.
    NotArchivable,
}

impl RetentionClass {
    pub const ALL: [RetentionClass; 8] = [
        Self::SorPermanent,
        Self::RollupPermanent,
        Self::RawRolling,
        Self::EventSlice,
        Self::EvaluationWindow,
        Self::DerivedRebuildable,
        Self::Ephemeral,
        Self::BuildArtifact,
    ];

    /// Name used in paths, manifests and logs (`"SOR_PERMANENT"` …).
    pub fn as_str(self) -> &'static str {
        match self {
            Self::SorPermanent => "SOR_PERMANENT",
            Self::RollupPermanent => "ROLLUP_PERMANENT",
            Self::RawRolling => "RAW_ROLLING",
            Self::EventSlice => "EVENT_SLICE",
            Self::EvaluationWindow => "EVALUATION_WINDOW",
            Self::DerivedRebuildable => "DERIVED_REBUILDABLE",
            Self::Ephemeral => "EPHEMERAL",
            Self::BuildArtifact => "BUILD_ARTIFACT",
        }
    }

    pub fn source_removal_rule(self) -> SourceRemovalRule {
        match self {
            Self::SorPermanent | Self::RollupPermanent | Self::EventSlice => {
                SourceRemovalRule::RequiresColdCopy
            }
            Self::EvaluationWindow => SourceRemovalRule::RetainedUntilDemoted,
            Self::RawRolling | Self::DerivedRebuildable | Self::Ephemeral => {
                SourceRemovalRule::AfterGrace
            }
            Self::BuildArtifact => SourceRemovalRule::NotArchivable,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StoragePolicy {
    pub schema_version: String,
    pub policy_id: String,
    pub budget_total: ByteSize,
    pub gate: StartGate,
    pub preflight: Preflight,
    pub census: CensusSpec,
    #[serde(rename = "zone")]
    pub zones: Vec<ZoneSpec>,
    #[serde(rename = "watermark")]
    pub watermarks: Vec<WatermarkSpec>,
    #[serde(rename = "store")]
    pub stores: Vec<StoreSpec>,
}

/// Start gate C10-04 (ARCHITECTURE.md §3-7).
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StartGate {
    pub min_free: ByteSize,
    pub min_runway_days: i64,
    pub sample_count: i64,
    pub min_sample_interval_hours: i64,
    pub max_consecutive_delta: ByteSize,
}

/// Per-job StorageBudget preflight: free ≥ max(min_free, write_multiplier × planned bytes).
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Preflight {
    pub min_free: ByteSize,
    pub write_multiplier: DecimalMilli,
}

/// Census cadence of the maintenance task (ARCHITECTURE.md §3-7 · §4-2): the volume free bytes are
/// one system call, the bytes per zone a directory walk, so they are measured on separate clocks.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CensusSpec {
    pub free_space_interval: DurationMs,
    pub zone_bytes_interval: DurationMs,
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ZoneSpec {
    pub id: String,
    pub name: String,
    pub cap: ByteSize,
}

/// One watermark step; the step applies when any of its present conditions holds.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WatermarkSpec {
    pub id: String,
    pub budget_used_pct_at_least: Option<i64>,
    pub free_below: Option<ByteSize>,
    pub runway_days_below: Option<i64>,
    #[serde(default)]
    pub on_write_failure: bool,
    pub actions: Vec<String>,
    pub trading_effect: String,
}

/// One storage contract row (ARCHITECTURE.md §3-2).
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StoreSpec {
    pub id: String,
    pub name: String,
    pub path: String,
    pub format: String,
    pub writer: String,
    pub readers: Vec<String>,
    pub class: RetentionClass,
    /// Role of the row's files as archive sources (default [`SourceRole::Original`]).
    #[serde(default)]
    pub source_role: SourceRole,
    /// Reason `class` differs from the ARCHITECTURE.md §3-2 class cell (the cell does not name
    /// it). `crypto-runtime maintain --plan` counts a reasoned difference as an override, a
    /// difference without a reason — or a reason on a row whose cell names the class — as an
    /// ARCH mismatch.
    #[serde(default)]
    pub arch_override: Option<String>,
    pub active_ttl: ActiveTtl,
    #[serde(default)]
    pub cap: CapSpec,
    pub zone: Option<String>,
    pub on_expiry: String,
    pub on_cap: String,
    #[serde(default)]
    pub tests: Vec<String>,
}

impl StoreSpec {
    /// Every reader is blank or a dash placeholder.
    pub fn has_no_readers(&self) -> bool {
        self.readers.iter().all(|reader| is_empty_value(reader))
    }

    /// A BUILD_ARTIFACT row without a reader is exempt from DP-2 "no consumer, no storage": build
    /// output, tool caches and the ballast reservation are cleaned by their own tool and never read
    /// by a decision (ARCHITECTURE.md §3-5).
    pub fn is_consumer_exempt(&self) -> bool {
        self.class == RetentionClass::BuildArtifact && self.has_no_readers()
    }
}

/// Active retention before the expiry action runs.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ActiveTtl {
    Permanent,
    Duration(DurationMs),
    Generations(u32),
    /// Lifetime tied to an external event, described in words ("job lifetime", "M verdict + 90d").
    Lifecycle(String),
    Lru,
}

/// Size bound: hard cap `bytes` and/or budget `zone`, optionally an `alarm` threshold. Neither
/// `bytes` nor `zone` = unbounded (an alarm alone warns but bounds nothing).
#[derive(Debug, Clone, Default, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CapSpec {
    pub bytes: Option<ByteSize>,
    pub zone: Option<String>,
    pub alarm: Option<ByteSize>,
}

/// A contract defect found by [`validate_storage_policy`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PolicyDefect {
    /// `store <id>`, `zone <id>`, `watermark <id>` or `policy`.
    pub subject: String,
    pub kind: DefectKind,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DefectKind {
    /// Neither a `bytes` cap nor a budget `zone`; `alarm_only` = the cap has only an alarm
    /// threshold, which warns but bounds nothing.
    Unbounded {
        alarm_only: bool,
    },
    /// Empty writer.
    Unowned,
    /// No reader: DP-2 "소비자 0이면 저장 0" (BUILD_ARTIFACT rows are exempt,
    /// [`StoreSpec::is_consumer_exempt`]).
    NoConsumer,
    UndefinedZone {
        zone: String,
    },
    ZoneSumMismatch {
        zones_total: u64,
        budget_total: u64,
    },
    DuplicateId {
        id: String,
    },
    InvalidValue {
        field: String,
        reason: String,
    },
}

impl DefectKind {
    /// Stable code for `maintain --plan` counters (`unbounded=0 unowned=0 no_consumer=0`).
    pub fn code(&self) -> &'static str {
        match self {
            Self::Unbounded { .. } => "unbounded",
            Self::Unowned => "unowned",
            Self::NoConsumer => "no_consumer",
            Self::UndefinedZone { .. } => "undefined_zone",
            Self::ZoneSumMismatch { .. } => "zone_sum_mismatch",
            Self::DuplicateId { .. } => "duplicate_id",
            Self::InvalidValue { .. } => "invalid_value",
        }
    }
}

impl fmt::Display for PolicyDefect {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.kind {
            DefectKind::Unbounded { alarm_only: true } => write!(
                f,
                "{}: {} (alarm-only cap: an alarm threshold bounds nothing, add bytes or zone)",
                self.subject,
                self.kind.code()
            ),
            _ => write!(
                f,
                "{}: {} ({:?})",
                self.subject,
                self.kind.code(),
                self.kind
            ),
        }
    }
}

/// Placeholders that mean "none" in a contract cell (ARCHITECTURE.md §3-2 writes "—").
const EMPTY_VALUE_MARKERS: [&str; 3] = ["\u{2014}", "-", "\u{2013}"];

/// Blank, or only a dash placeholder (em dash, hyphen, en dash) after trimming.
pub fn is_empty_value(text: &str) -> bool {
    let text = text.trim();
    text.is_empty() || EMPTY_VALUE_MARKERS.contains(&text)
}

/// Reads and parses a storage policy file (no semantic validation, see
/// [`validate_storage_policy`]).
pub fn load_storage_policy(path: &Path) -> Result<StoragePolicy, RetentionError> {
    let text = std::fs::read_to_string(path).map_err(RetentionError::io(path))?;
    parse_storage_policy(&text)
}

/// Parses policy TOML text: syntax, float ban, schema (unknown keys = error), value units.
pub fn parse_storage_policy(text: &str) -> Result<StoragePolicy, RetentionError> {
    let value = toml::Value::Table(toml::from_str(text)?);
    let mut floats = Vec::new();
    collect_float_keys(&value, "", &mut floats);
    if !floats.is_empty() {
        return Err(RetentionError::Policy(format!(
            "TOML float values are forbidden (ARCHITECTURE.md §5-6), use integers or decimal strings: {}",
            floats.join(", ")
        )));
    }
    let policy: StoragePolicy = value.try_into()?;
    if policy.schema_version != STORAGE_POLICY_SCHEMA {
        return Err(RetentionError::Policy(format!(
            "schema_version {:?} is not {STORAGE_POLICY_SCHEMA:?}",
            policy.schema_version
        )));
    }
    Ok(policy)
}

fn collect_float_keys(value: &toml::Value, path: &str, out: &mut Vec<String>) {
    match value {
        toml::Value::Float(_) => {
            out.push(if path.is_empty() { "<root>" } else { path }.to_string())
        }
        toml::Value::Table(table) => {
            for (key, item) in table {
                let child = if path.is_empty() {
                    key.clone()
                } else {
                    format!("{path}.{key}")
                };
                collect_float_keys(item, &child, out);
            }
        }
        toml::Value::Array(items) => {
            for (index, item) in items.iter().enumerate() {
                collect_float_keys(item, &format!("{path}[{index}]"), out);
            }
        }
        toml::Value::String(_)
        | toml::Value::Integer(_)
        | toml::Value::Boolean(_)
        | toml::Value::Datetime(_) => {}
    }
}

/// Every contract defect, in file order: duplicate ids, row defects (unbounded — no `bytes` and
/// no `zone`, an alarm alone included; unowned — writer blank or a dash; no_consumer — every
/// reader blank or a dash, BUILD_ARTIFACT rows exempt; undefined zone; `cap.zone` ≠ row `zone`),
/// watermark values, zone sum ≠ budget_total.
pub fn validate_storage_policy(policy: &StoragePolicy) -> Vec<PolicyDefect> {
    let mut defects = Vec::new();
    let zone_ids = collect_unique_ids(
        policy.zones.iter().map(|z| z.id.as_str()),
        "zone",
        &mut defects,
    );
    collect_unique_ids(
        policy.watermarks.iter().map(|w| w.id.as_str()),
        "watermark",
        &mut defects,
    );
    collect_unique_ids(
        policy.stores.iter().map(|s| s.id.as_str()),
        "store",
        &mut defects,
    );
    for store in &policy.stores {
        let subject = format!("store {}", store.id);
        let mut push = |kind| {
            defects.push(PolicyDefect {
                subject: subject.clone(),
                kind,
            })
        };
        if store.cap.bytes.is_none() && store.cap.zone.is_none() {
            push(DefectKind::Unbounded {
                alarm_only: store.cap.alarm.is_some(),
            });
        }
        if is_empty_value(&store.writer) {
            push(DefectKind::Unowned);
        }
        if store.has_no_readers() && !store.is_consumer_exempt() {
            push(DefectKind::NoConsumer);
        }
        for zone in [&store.zone, &store.cap.zone].into_iter().flatten() {
            if !zone_ids.contains(zone.as_str()) {
                push(DefectKind::UndefinedZone { zone: zone.clone() });
            }
        }
        if let Some(cap_zone) = &store.cap.zone
            && store.zone.as_ref() != Some(cap_zone)
        {
            push(DefectKind::InvalidValue {
                field: "cap.zone".to_string(),
                reason: format!(
                    "cap zone {cap_zone} differs from the row zone {:?}",
                    store.zone
                ),
            });
        }
        if let ActiveTtl::Generations(0) = store.active_ttl {
            push(DefectKind::InvalidValue {
                field: "active_ttl.generations".to_string(),
                reason: "must be at least 1".to_string(),
            });
        }
    }
    for watermark in &policy.watermarks {
        if let Some(pct) = watermark.budget_used_pct_at_least
            && !(0..=100).contains(&pct)
        {
            defects.push(PolicyDefect {
                subject: format!("watermark {}", watermark.id),
                kind: DefectKind::InvalidValue {
                    field: "budget_used_pct_at_least".to_string(),
                    reason: format!("{pct} is outside 0..=100"),
                },
            });
        }
    }
    let zones_total = policy
        .zones
        .iter()
        .fold(0u64, |sum, zone| sum.saturating_add(zone.cap.0));
    if zones_total != policy.budget_total.0 {
        defects.push(PolicyDefect {
            subject: "policy".to_string(),
            kind: DefectKind::ZoneSumMismatch {
                zones_total,
                budget_total: policy.budget_total.0,
            },
        });
    }
    defects
}

fn collect_unique_ids<'a>(
    ids: impl Iterator<Item = &'a str>,
    subject: &str,
    defects: &mut Vec<PolicyDefect>,
) -> BTreeSet<&'a str> {
    let mut seen = BTreeSet::new();
    for id in ids {
        if id.trim().is_empty() {
            defects.push(PolicyDefect {
                subject: format!("{subject} <empty>"),
                kind: DefectKind::InvalidValue {
                    field: "id".to_string(),
                    reason: "empty id".to_string(),
                },
            });
        } else if !seen.insert(id) {
            defects.push(PolicyDefect {
                subject: format!("{subject} {id}"),
                kind: DefectKind::DuplicateId { id: id.to_string() },
            });
        }
    }
    seen
}
