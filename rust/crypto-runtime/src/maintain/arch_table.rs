//! Reads the storage contract table ARCHITECTURE.md §3-2 (the human canonical copy) and compares
//! it with the machine copy `config/v3/storage_policy.toml` row by row (id = `#` column, name =
//! `저장소` column, verbatim; readers = the `reader` cell and the policy `readers` must agree on
//! whether the row has a consumer — both "—" or both naming one; class = the `클래스` cell must
//! name the policy class as a whole token, otherwise the policy row carries
//! `arch_override = "<reason>"`). Registry routes (§3-3) are checked against the same policy rows.
//!
//! An override may keep or tighten, never loosen, when originals are unlinked: the policy class's
//! [`SourceRemovalRule`] must be at least as strict ([`compute_removal_strictness`]) as the rule of
//! every class the cell names; a cell naming no class (`—`, `원 클래스 유지` …) accepts only the
//! strictest tier. A looser override is [`ArchMismatch::OverrideLoosensRemoval`].
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::path::Path;

use crypto_domain::stream_registry::STREAM_REGISTRY;
use crypto_store::retention::{
    RetentionClass, SourceRemovalRule, StoragePolicy, StoreSpec, is_empty_value,
};
use serde::Deserialize;
use serde::de::IntoDeserializer;

use crate::error::StorageCommandError;

/// Heading line prefix of the storage contract section.
pub const ARCH_STORE_SECTION_HEADING: &str = "### §3-2.";
/// Header cell of the class column in the §3-2 table.
pub const ARCH_CLASS_HEADER: &str = "클래스";
/// Header cell of the reader column in the §3-2 table.
pub const ARCH_READER_HEADER: &str = "reader";

/// One data row of the §3-2 table.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArchStoreRow {
    pub id: String,
    pub name: String,
    /// `reader` cell, verbatim ("—" = no consumer).
    pub readers: String,
    /// `클래스` cell, verbatim.
    pub class: String,
    /// 1-based line number in ARCHITECTURE.md.
    pub line: usize,
}

/// A policy class the ARCH class cell does not name, explained by the row's `arch_override`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ArchOverride {
    pub id: String,
    pub arch: String,
    pub policy: &'static str,
    pub reason: String,
}

impl fmt::Display for ArchOverride {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "store {} class: ARCH {:?} != policy {}: {}",
            self.id, self.arch, self.policy, self.reason
        )
    }
}

/// Result of comparing the policy with ARCHITECTURE.md.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ArchComparison {
    pub mismatches: Vec<ArchMismatch>,
    pub overrides: Vec<ArchOverride>,
}

/// A difference between ARCHITECTURE.md (§3-2 rows, §3-3 registry) and the policy file.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ArchMismatch {
    /// ARCH row without a policy `[[store]]`.
    MissingInPolicy { id: String, name: String },
    /// Policy `[[store]]` without an ARCH row.
    MissingInArch { id: String },
    NameDiffers {
        id: String,
        arch: String,
        policy: String,
    },
    /// The ARCH reader cell and the policy `readers` disagree on whether the row has a consumer
    /// ("—" on one side, a reader on the other).
    ReadersDiffer {
        id: String,
        arch: String,
        policy: Vec<String>,
    },
    /// The ARCH class cell does not name the policy class and the row has no `arch_override`
    /// reason.
    ClassDiffers {
        id: String,
        arch: String,
        policy: &'static str,
    },
    /// `arch_override` on a row whose ARCH class cell already names the policy class.
    UnusedOverride { id: String, policy: &'static str },
    /// `arch_override` to a class whose source-removal rule unlinks originals sooner than the
    /// ARCH class cell allows (a cell naming no class allows only the strictest tier).
    OverrideLoosensRemoval {
        id: String,
        arch: String,
        policy: &'static str,
    },
    /// The same `#` twice in the ARCH table.
    DuplicateInArch { id: String },
    /// A persisted registry stream (§3-3) lands in a storage row the policy does not declare.
    UnroutedStream {
        stream: &'static str,
        store: &'static str,
    },
}

impl fmt::Display for ArchMismatch {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::MissingInPolicy { id, name } => {
                write!(
                    f,
                    "store {id} ({name}) is in ARCH §3-2 but not in the policy"
                )
            }
            Self::MissingInArch { id } => {
                write!(f, "store {id} is in the policy but not in ARCH §3-2")
            }
            Self::NameDiffers { id, arch, policy } => {
                write!(f, "store {id} name: ARCH {arch:?} != policy {policy:?}")
            }
            Self::ReadersDiffer { id, arch, policy } => write!(
                f,
                "store {id} readers: ARCH {arch:?} and policy {policy:?} disagree on whether the row has a consumer"
            ),
            Self::ClassDiffers { id, arch, policy } => write!(
                f,
                "store {id} class: ARCH {arch:?} does not name policy {policy} and the row has no arch_override reason"
            ),
            Self::UnusedOverride { id, policy } => write!(
                f,
                "store {id} has arch_override but the ARCH class cell already names {policy}"
            ),
            Self::OverrideLoosensRemoval { id, arch, policy } => write!(
                f,
                "store {id} class: arch_override {policy} would unlink originals sooner than ARCH {arch:?} allows (an override may only keep or tighten the source-removal rule)"
            ),
            Self::DuplicateInArch { id } => write!(f, "store {id} appears twice in ARCH §3-2"),
            Self::UnroutedStream { stream, store } => write!(
                f,
                "registry {stream} is stored in row {store}, which the policy does not declare"
            ),
        }
    }
}

impl ArchMismatch {
    /// The storage row (`#` id) the mismatch is about.
    pub fn store_id(&self) -> &str {
        match self {
            Self::MissingInPolicy { id, .. }
            | Self::MissingInArch { id }
            | Self::NameDiffers { id, .. }
            | Self::ReadersDiffer { id, .. }
            | Self::ClassDiffers { id, .. }
            | Self::UnusedOverride { id, .. }
            | Self::OverrideLoosensRemoval { id, .. }
            | Self::DuplicateInArch { id } => id,
            Self::UnroutedStream { store, .. } => store,
        }
    }
}

/// Reads ARCHITECTURE.md and returns the §3-2 data rows.
pub fn load_arch_store_rows(path: &Path) -> Result<Vec<ArchStoreRow>, StorageCommandError> {
    let text = std::fs::read_to_string(path).map_err(StorageCommandError::io(path))?;
    read_arch_store_rows(&text).map_err(|reason| StorageCommandError::ArchTable {
        path: path.to_path_buf(),
        reason,
    })
}

/// Data rows of the first Markdown table in the section headed [`ARCH_STORE_SECTION_HEADING`]
/// (section ends at the next `##`/`###` heading). The header row (`#` first cell) locates the
/// [`ARCH_READER_HEADER`] and [`ARCH_CLASS_HEADER`] columns; it and the separator row are
/// skipped. A missing section, a header without those columns, a data row before the header or
/// without a reader or class cell, or a table without data rows is an error.
pub fn read_arch_store_rows(text: &str) -> Result<Vec<ArchStoreRow>, String> {
    let mut in_section = false;
    let mut found_section = false;
    let mut columns: Option<(usize, usize)> = None;
    let mut rows = Vec::new();
    for (index, line) in text.lines().enumerate() {
        if line.starts_with(ARCH_STORE_SECTION_HEADING) {
            in_section = true;
            found_section = true;
            continue;
        }
        if in_section && (line.starts_with("## ") || line.starts_with("### ")) {
            break;
        }
        if !in_section || !line.starts_with('|') {
            continue;
        }
        let cells: Vec<&str> = line.split('|').map(str::trim).collect();
        let (Some(id), Some(name)) = (cells.get(1), cells.get(2)) else {
            return Err(format!(
                "line {}: table row has fewer than 2 cells",
                index + 1
            ));
        };
        if *id == "#" {
            let find = |header: &str| {
                cells
                    .iter()
                    .position(|cell| *cell == header)
                    .ok_or_else(|| format!("line {}: header has no {header:?} column", index + 1))
            };
            columns = Some((find(ARCH_READER_HEADER)?, find(ARCH_CLASS_HEADER)?));
            continue;
        }
        let is_separator = id.chars().all(|c| c == '-' || c == ':') && !id.is_empty();
        if is_separator {
            continue;
        }
        if id.is_empty() || name.is_empty() {
            return Err(format!("line {}: empty `#` or `저장소` cell", index + 1));
        }
        let Some((reader_column, class_column)) = columns else {
            return Err(format!(
                "line {}: data row before the header row",
                index + 1
            ));
        };
        let cell = |column: usize, what: &str| {
            cells
                .get(column)
                .filter(|cell| !cell.is_empty())
                .map(|cell| (*cell).to_string())
                .ok_or_else(|| format!("line {}: empty or missing {what} cell", index + 1))
        };
        rows.push(ArchStoreRow {
            id: (*id).to_string(),
            name: (*name).to_string(),
            readers: cell(reader_column, "reader")?,
            class: cell(class_column, "class")?,
            line: index + 1,
        });
    }
    if !found_section {
        return Err(format!("heading {ARCH_STORE_SECTION_HEADING:?} not found"));
    }
    if rows.is_empty() {
        return Err("the section has no table rows".to_string());
    }
    Ok(rows)
}

/// ARCH rows vs policy stores (id set, verbatim names, consumer present on both sides or on
/// neither, classes), then registry routes; ARCH order first, policy-only ids after.
pub fn evaluate_arch_mismatches(
    policy: &StoragePolicy,
    arch_rows: &[ArchStoreRow],
) -> ArchComparison {
    let mut comparison = ArchComparison::default();
    let mismatches = &mut comparison.mismatches;
    let policy_stores: BTreeMap<&str, &StoreSpec> = policy
        .stores
        .iter()
        .map(|store| (store.id.as_str(), store))
        .collect();
    let mut arch_ids = BTreeSet::new();
    for row in arch_rows {
        if !arch_ids.insert(row.id.as_str()) {
            mismatches.push(ArchMismatch::DuplicateInArch { id: row.id.clone() });
            continue;
        }
        let Some(store) = policy_stores.get(row.id.as_str()) else {
            mismatches.push(ArchMismatch::MissingInPolicy {
                id: row.id.clone(),
                name: row.name.clone(),
            });
            continue;
        };
        if store.name != row.name {
            mismatches.push(ArchMismatch::NameDiffers {
                id: row.id.clone(),
                arch: row.name.clone(),
                policy: store.name.clone(),
            });
        }
        if is_empty_value(&row.readers) != store.has_no_readers() {
            mismatches.push(ArchMismatch::ReadersDiffer {
                id: row.id.clone(),
                arch: row.readers.clone(),
                policy: store.readers.clone(),
            });
        }
        let class = store.class.as_str();
        let reason = store
            .arch_override
            .as_deref()
            .map(str::trim)
            .filter(|reason| !reason.is_empty());
        let named = read_named_classes(&row.class);
        match (named.contains(&store.class), reason) {
            (true, _) if store.arch_override.is_some() => {
                mismatches.push(ArchMismatch::UnusedOverride {
                    id: row.id.clone(),
                    policy: class,
                });
            }
            (true, _) => {}
            (false, Some(_)) if loosens_source_removal(store.class, &named) => {
                mismatches.push(ArchMismatch::OverrideLoosensRemoval {
                    id: row.id.clone(),
                    arch: row.class.clone(),
                    policy: class,
                });
            }
            (false, Some(reason)) => comparison.overrides.push(ArchOverride {
                id: row.id.clone(),
                arch: row.class.clone(),
                policy: class,
                reason: reason.to_string(),
            }),
            (false, None) => mismatches.push(ArchMismatch::ClassDiffers {
                id: row.id.clone(),
                arch: row.class.clone(),
                policy: class,
            }),
        }
    }
    for store in &policy.stores {
        if !arch_ids.contains(store.id.as_str()) {
            mismatches.push(ArchMismatch::MissingInArch {
                id: store.id.clone(),
            });
        }
    }
    for stream in STREAM_REGISTRY {
        for &store in stream.storage.store_rows() {
            if !policy_stores.contains_key(store) {
                mismatches.push(ArchMismatch::UnroutedStream {
                    stream: stream.id,
                    store,
                });
            }
        }
    }
    comparison
}

/// Strictness of a source-removal rule (ARCHITECTURE.md §3-5 · §3-6 ⑥), higher = originals kept
/// longer: `NotArchivable` = `RequiresColdCopy` (2, the archive job never unlinks them) >
/// `RetainedUntilDemoted` (1, kept until demoted) > `AfterGrace` (0, unlinked after the reader
/// grace).
pub fn compute_removal_strictness(rule: SourceRemovalRule) -> u8 {
    match rule {
        SourceRemovalRule::NotArchivable | SourceRemovalRule::RequiresColdCopy => 2,
        SourceRemovalRule::RetainedUntilDemoted => 1,
        SourceRemovalRule::AfterGrace => 0,
    }
}

/// The strictest tier of [`compute_removal_strictness`], required of an override whose ARCH cell
/// names no class.
const STRICTEST_REMOVAL: u8 = 2;

/// `class` would unlink originals sooner than the strictest rule among `named` (the classes the
/// ARCH cell names; none named = the strictest tier is required).
fn loosens_source_removal(class: RetentionClass, named: &[RetentionClass]) -> bool {
    let required = named
        .iter()
        .map(|named| compute_removal_strictness(named.source_removal_rule()))
        .max()
        .unwrap_or(STRICTEST_REMOVAL);
    compute_removal_strictness(class.source_removal_rule()) < required
}

/// Retention classes the cell names as whole tokens (a token = a maximal run of ASCII letters,
/// digits and `_`), in cell order.
fn read_named_classes(cell: &str) -> Vec<RetentionClass> {
    cell.split(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
        .filter_map(|token| {
            let parsed: Result<RetentionClass, serde::de::value::Error> =
                RetentionClass::deserialize(token.into_deserializer());
            parsed.ok()
        })
        .collect()
}
