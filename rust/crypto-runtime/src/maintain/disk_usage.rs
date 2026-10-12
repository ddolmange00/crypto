//! Current bytes per storage row, read-only (file metadata only, no file content, no symlink or
//! junction traversal). Location grammar of the policy `path` field (documented in
//! `config/v3/storage_policy.toml`):
//! - locations separated by [`LOCATION_SEPARATOR`];
//! - fixed prefix = leading `/`-segments before the first segment holding a template character
//!   ([`TEMPLATE_CHARS`]) or an empty segment;
//! - absolute locations and locations without a fixed prefix are unmeasured (listed, never 0);
//! - a directory that is another location's fixed prefix is skipped by the enclosing walk, so the
//!   deepest prefix owns its bytes; a prefix repeated by a later row is measured once, under the
//!   first row, and the later row records it as shared;
//! - a link (symlink or junction) at a fixed prefix, on the way to it or inside a walk is never
//!   followed and is listed as unmeasured (`link`), never counted as 0;
//! - archive-tier location (`<prefix>/<class>/<store>/…`, the crypto-store archive layout
//!   `<CLASS>/<store>/<partition>/part-<gen>.parquet`): bytes under `<prefix>/<CLASS>/<row id>/`
//!   are that origin row's share (the plan adds it to the origin row's zone, ARCHITECTURE.md §3-2
//!   row s "원 구역에 합산"), the archive writer lock is the archive row's own, every other entry
//!   under the prefix that holds bytes outside the other rows' locations is legacy;
//! - unattributed = bytes under [`DATA_ROOT`] outside every row location, plus archive legacy.
use std::collections::{BTreeMap, BTreeSet};
use std::io;
use std::path::{Path, PathBuf};

use crypto_store::retention::{RetentionClass, StoreSpec, WRITER_LOCK_FILE};
use serde::Deserialize;
use serde::de::IntoDeserializer;

use crate::error::StorageCommandError;

pub const LOCATION_SEPARATOR: &str = " · ";
pub const TEMPLATE_CHARS: &[char] = &['<', '>', '*', '{', '}', '='];
/// Directory holding every v3 store and the legacy Arm A stores (ARCHITECTURE.md §3-1 · §3-9).
pub const DATA_ROOT: &str = "data";
/// Template segments that follow the fixed prefix of an archive-tier location.
pub const ARCHIVE_LAYOUT_SEGMENTS: [&str; 2] = ["<class>", "<store>"];

/// Where a location's bytes can be measured.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LocationPrefix {
    /// `/`-joined path relative to the repository root.
    Relative(String),
    Unmeasured(UnmeasuredReason),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UnmeasuredReason {
    /// Absolute or `..` path: outside the repository, never walked.
    OutsideRoot,
    /// Tool-defined location such as `<uv cache>`.
    NoFixedPrefix,
    /// Symlink or junction: never followed.
    Link,
}

impl UnmeasuredReason {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::OutsideRoot => "outside_root",
            Self::NoFixedPrefix => "no_fixed_prefix",
            Self::Link => "link",
        }
    }
}

/// Measured bytes of one storage row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StoreUsage {
    pub store_id: String,
    /// For an archive row: origin shares plus its own files, legacy excluded.
    pub bytes: u64,
    /// Locations or paths not measured: (location text or relative path, reason).
    pub unmeasured: Vec<(String, UnmeasuredReason)>,
    /// Locations whose fixed prefix an earlier row already measures: (location text, owner id).
    pub shared: Vec<(String, String)>,
}

/// Archive-tier bytes of one archive location, split by origin row.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ArchiveUsage {
    /// Archive row id (row s).
    pub store_id: String,
    /// Fixed prefix of the archive location (`data/archive`).
    pub prefix: String,
    /// Bytes under `<prefix>/<CLASS>/<origin>/` per origin row id.
    pub origins: BTreeMap<String, u64>,
    /// Origin rows whose copies hold a link (their share is a lower bound).
    pub partial_origins: BTreeSet<String>,
    /// Entries under the prefix outside the archive layout: (relative path, bytes).
    pub legacy: Vec<(String, u64)>,
}

/// Bytes under [`DATA_ROOT`] that no row location covers (legacy Arm A stores included).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct UnattributedUsage {
    pub bytes: u64,
    /// Children of [`DATA_ROOT`] with unattributed bytes, then archive legacy entries.
    pub entries: Vec<(String, u64)>,
    /// Links not followed (relative paths): `bytes` is a lower bound when non-empty.
    pub links: Vec<String>,
}

/// Everything `maintain --plan` measures on disk.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DiskUsage {
    /// In policy row order.
    pub stores: Vec<StoreUsage>,
    pub archives: Vec<ArchiveUsage>,
    pub unattributed: UnattributedUsage,
}

/// Fixed prefix of one location (see module docs).
pub fn compute_location_prefix(location: &str) -> LocationPrefix {
    let location = location.trim();
    let first = location.split('/').next().unwrap_or_default();
    if location.starts_with('/') || location.starts_with('\\') || first.contains(':') {
        return LocationPrefix::Unmeasured(UnmeasuredReason::OutsideRoot);
    }
    let mut segments = Vec::new();
    for segment in location.split('/') {
        if segment.is_empty() || segment.contains(TEMPLATE_CHARS) {
            break;
        }
        if segment == ".." {
            return LocationPrefix::Unmeasured(UnmeasuredReason::OutsideRoot);
        }
        if segment != "." {
            segments.push(segment);
        }
    }
    if segments.is_empty() {
        LocationPrefix::Unmeasured(UnmeasuredReason::NoFixedPrefix)
    } else {
        LocationPrefix::Relative(segments.join("/"))
    }
}

/// `repo_root` joined with the `/`-separated relative `prefix`.
pub fn build_prefix_path(repo_root: &Path, prefix: &str) -> PathBuf {
    prefix
        .split('/')
        .fold(repo_root.to_path_buf(), |path, segment| path.join(segment))
}

/// A location whose segments after the fixed prefix start with [`ARCHIVE_LAYOUT_SEGMENTS`].
fn is_archive_location(location: &str, prefix: &str) -> bool {
    let mut rest = location
        .trim()
        .split('/')
        .filter(|segment| *segment != ".")
        .skip(prefix.split('/').count());
    ARCHIVE_LAYOUT_SEGMENTS
        .iter()
        .all(|expected| rest.next() == Some(*expected))
}

/// Resolve the same archive-tier declaration as the storage census, without scanning disk.
#[cfg_attr(not(feature = "live"), expect(dead_code))] // Used only by the live resident checkpoint retention (live/recorder/resident/command/checkpoint_*.rs, services/retention.rs).
pub(crate) fn read_archive_root(
    stores: &[StoreSpec],
    repo_root: &Path,
) -> Result<PathBuf, StorageCommandError> {
    let mut prefixes = BTreeSet::new();
    for location in stores.iter().flat_map(|store| store.path.split(LOCATION_SEPARATOR)) {
        if let LocationPrefix::Relative(prefix) = compute_location_prefix(location)
            && is_archive_location(location, &prefix)
        {
            prefixes.insert(prefix);
        }
    }
    if prefixes.len() != 1 {
        return Err(StorageCommandError::ArchiveRootNotDeclared { count: prefixes.len() });
    }
    let prefix = prefixes.into_iter().next().ok_or(
        StorageCommandError::ArchiveRootNotDeclared { count: 0 }
    )?;
    Ok(build_prefix_path(repo_root, &prefix))
}

struct OwnedLocation {
    prefix: String,
    owner: usize,
    is_archive: bool,
}

/// Bytes currently under every row's locations (policy row order), the archive shares and the
/// unattributed bytes under [`DATA_ROOT`].
pub fn compute_disk_usage(
    stores: &[StoreSpec],
    repo_root: &Path,
) -> Result<DiskUsage, StorageCommandError> {
    let mut usages: Vec<StoreUsage> = stores
        .iter()
        .map(|store| StoreUsage {
            store_id: store.id.clone(),
            bytes: 0,
            unmeasured: Vec::new(),
            shared: Vec::new(),
        })
        .collect();
    // First owner of a prefix wins.
    let mut owned: Vec<OwnedLocation> = Vec::new();
    for (index, store) in stores.iter().enumerate() {
        for location in store.path.split(LOCATION_SEPARATOR) {
            let location = location.trim();
            match compute_location_prefix(location) {
                LocationPrefix::Unmeasured(reason) => {
                    usages[index]
                        .unmeasured
                        .push((location.to_string(), reason));
                }
                LocationPrefix::Relative(prefix) => {
                    match owned.iter().find(|known| known.prefix == prefix) {
                        Some(known) => {
                            let owner_id = stores[known.owner].id.clone();
                            usages[index].shared.push((location.to_string(), owner_id));
                        }
                        None => owned.push(OwnedLocation {
                            is_archive: is_archive_location(location, &prefix),
                            prefix,
                            owner: index,
                        }),
                    }
                }
            }
        }
    }
    let prefixes: BTreeSet<&str> = owned.iter().map(|known| known.prefix.as_str()).collect();
    let row_ids: BTreeSet<&str> = stores.iter().map(|store| store.id.as_str()).collect();
    let mut archives = Vec::new();
    let mut unattributed = UnattributedUsage::default();
    for location in &owned {
        let usage = &mut usages[location.owner];
        let tree = if location.is_archive {
            let scan = compute_archive_usage(repo_root, &location.prefix, &prefixes, &row_ids)?;
            for (path, bytes) in &scan.archive.legacy {
                unattributed.bytes = unattributed.bytes.saturating_add(*bytes);
                unattributed.entries.push((path.clone(), *bytes));
            }
            unattributed.links.extend(scan.legacy_links);
            let mut archive = scan.archive;
            archive.store_id = usage.store_id.clone();
            archives.push(archive);
            scan.attributed
        } else {
            compute_tree_bytes(repo_root, &location.prefix, &prefixes)?
        };
        usage.bytes = usage.bytes.saturating_add(tree.bytes);
        usage.unmeasured.extend(
            tree.links
                .into_iter()
                .map(|link| (link, UnmeasuredReason::Link)),
        );
    }
    compute_unattributed_usage(repo_root, &prefixes, &mut unattributed)?;
    Ok(DiskUsage {
        stores: usages,
        archives,
        unattributed,
    })
}

/// Bytes of a walk and the links it did not follow (relative paths).
#[derive(Debug, Default)]
struct TreeBytes {
    bytes: u64,
    links: Vec<String>,
}

impl TreeBytes {
    fn add(&mut self, other: TreeBytes) {
        self.bytes = self.bytes.saturating_add(other.bytes);
        self.links.extend(other.links);
    }
}

struct ArchiveScan {
    archive: ArchiveUsage,
    /// Origin shares plus the archive's own files, links inside that area.
    attributed: TreeBytes,
    /// Links inside legacy entries.
    legacy_links: Vec<String>,
}

/// Splits the archive location `prefix` into origin shares, own files and legacy entries (module
/// docs). Children that are other owned prefixes (`_staging`, `_manifest`, the retention log) are
/// measured by their own locations.
fn compute_archive_usage(
    repo_root: &Path,
    prefix: &str,
    prefixes: &BTreeSet<&str>,
    row_ids: &BTreeSet<&str>,
) -> Result<ArchiveScan, StorageCommandError> {
    let mut scan = ArchiveScan {
        archive: ArchiveUsage {
            prefix: prefix.to_string(),
            ..ArchiveUsage::default()
        },
        attributed: TreeBytes::default(),
        legacy_links: Vec::new(),
    };
    let start = match locate_measure_root(repo_root, prefix)? {
        MeasureRoot::Missing => return Ok(scan),
        MeasureRoot::Link => {
            scan.attributed.links.push(prefix.to_string());
            return Ok(scan);
        }
        MeasureRoot::File(len) => {
            scan.archive.legacy.push((prefix.to_string(), len));
            return Ok(scan);
        }
        MeasureRoot::Dir(path) => path,
    };
    for child in read_dir_children(&start, prefix)? {
        if prefixes.contains(child.relative.as_str()) {
            continue;
        }
        if child.is_link {
            scan.attributed.links.push(child.relative);
        } else if child.is_file && child.name == WRITER_LOCK_FILE {
            scan.attributed.bytes = scan.attributed.bytes.saturating_add(child.len);
        } else if child.is_dir && is_retention_class_name(&child.name) {
            let origins = read_dir_children(&child.path, &child.relative)?;
            for origin in origins {
                let is_row = row_ids.contains(origin.name.as_str());
                if origin.is_link {
                    if is_row {
                        scan.archive.partial_origins.insert(origin.name.clone());
                    }
                    scan.attributed.links.push(origin.relative);
                } else if origin.is_dir && is_row {
                    let tree = compute_tree_bytes(repo_root, &origin.relative, prefixes)?;
                    if !tree.links.is_empty() {
                        scan.archive.partial_origins.insert(origin.name.clone());
                    }
                    let share = scan.archive.origins.entry(origin.name).or_default();
                    *share = share.saturating_add(tree.bytes);
                    scan.attributed.add(tree);
                } else {
                    let tree = compute_child_bytes(repo_root, &origin, prefixes)?;
                    push_legacy(&mut scan, origin.relative, tree);
                }
            }
        } else {
            let tree = compute_child_bytes(repo_root, &child, prefixes)?;
            push_legacy(&mut scan, child.relative, tree);
        }
    }
    Ok(scan)
}

/// Legacy entry with bytes (a directory that only holds other rows' locations, such as the
/// staging-export parent of rows x·y, has none and is not listed); its links always are.
fn push_legacy(scan: &mut ArchiveScan, relative: String, tree: TreeBytes) {
    if tree.bytes > 0 {
        scan.archive.legacy.push((relative, tree.bytes));
    }
    scan.legacy_links.extend(tree.links);
}

/// Children of [`DATA_ROOT`] outside every owned prefix, one entry per child with bytes.
fn compute_unattributed_usage(
    repo_root: &Path,
    prefixes: &BTreeSet<&str>,
    unattributed: &mut UnattributedUsage,
) -> Result<(), StorageCommandError> {
    let start = match locate_measure_root(repo_root, DATA_ROOT)? {
        MeasureRoot::Missing => return Ok(()),
        MeasureRoot::Link => {
            unattributed.links.push(DATA_ROOT.to_string());
            return Ok(());
        }
        MeasureRoot::File(len) => {
            unattributed.bytes = unattributed.bytes.saturating_add(len);
            unattributed.entries.push((DATA_ROOT.to_string(), len));
            return Ok(());
        }
        MeasureRoot::Dir(path) => path,
    };
    let mut entries = Vec::new();
    for child in read_dir_children(&start, DATA_ROOT)? {
        if prefixes.contains(child.relative.as_str()) {
            continue;
        }
        let tree = compute_child_bytes(repo_root, &child, prefixes)?;
        unattributed.links.extend(tree.links);
        if tree.bytes > 0 {
            unattributed.bytes = unattributed.bytes.saturating_add(tree.bytes);
            entries.push((child.relative, tree.bytes));
        }
    }
    // Data-root children first, archive legacy (already collected) after.
    entries.append(&mut unattributed.entries);
    unattributed.entries = entries;
    Ok(())
}

/// Directory name that is a retention class (`SOR_PERMANENT` …), the archive `<CLASS>` level.
fn is_retention_class_name(name: &str) -> bool {
    let parsed: Result<RetentionClass, serde::de::value::Error> =
        RetentionClass::deserialize(name.into_deserializer());
    parsed.is_ok_and(|class| class.as_str() == name)
}

enum MeasureRoot {
    Missing,
    Link,
    File(u64),
    Dir(PathBuf),
}

/// Resolves `repo_root/prefix` without following links: a link at the prefix or at any segment
/// on the way to it = [`MeasureRoot::Link`]; a missing segment or a file on the way = missing.
fn locate_measure_root(repo_root: &Path, prefix: &str) -> Result<MeasureRoot, StorageCommandError> {
    let mut path = repo_root.to_path_buf();
    let mut last: Option<std::fs::Metadata> = None;
    for segment in prefix.split('/') {
        if last.as_ref().is_some_and(|metadata| !metadata.is_dir()) {
            return Ok(MeasureRoot::Missing);
        }
        path.push(segment);
        match read_metadata_if_present(&path)? {
            None => return Ok(MeasureRoot::Missing),
            Some(metadata) if metadata.file_type().is_symlink() => return Ok(MeasureRoot::Link),
            Some(metadata) => last = Some(metadata),
        }
    }
    Ok(match last {
        Some(metadata) if metadata.is_file() => MeasureRoot::File(metadata.len()),
        Some(metadata) if metadata.is_dir() => MeasureRoot::Dir(path),
        _ => MeasureRoot::Missing,
    })
}

/// One directory entry, typed without following links.
struct DirChild {
    name: String,
    /// `/`-joined path relative to the repository root.
    relative: String,
    path: PathBuf,
    is_link: bool,
    is_dir: bool,
    is_file: bool,
    /// File length (0 for directories and links).
    len: u64,
}

/// Entries of `dir` sorted by name (`relative` = its path relative to the repository root).
/// Entries that vanish while listing are skipped; a directory that vanished lists nothing.
fn read_dir_children(dir: &Path, relative: &str) -> Result<Vec<DirChild>, StorageCommandError> {
    let entries = match std::fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(StorageCommandError::io(dir)(e)),
    };
    let mut children = Vec::new();
    for entry in entries {
        let entry = entry.map_err(StorageCommandError::io(dir))?;
        let name = entry.file_name().to_string_lossy().into_owned();
        let path = entry.path();
        let file_type = match entry.file_type() {
            Ok(file_type) => file_type,
            Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
            Err(e) => return Err(StorageCommandError::io(&path)(e)),
        };
        let is_file = file_type.is_file();
        let len = if is_file {
            match entry.metadata() {
                Ok(metadata) => metadata.len(),
                Err(e) if e.kind() == io::ErrorKind::NotFound => continue,
                Err(e) => return Err(StorageCommandError::io(&path)(e)),
            }
        } else {
            0
        };
        children.push(DirChild {
            relative: format!("{relative}/{name}"),
            name,
            path,
            is_link: file_type.is_symlink(),
            is_dir: file_type.is_dir(),
            is_file,
            len,
        });
    }
    children.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(children)
}

/// Bytes of one listed child: its length, its tree, or a link.
fn compute_child_bytes(
    repo_root: &Path,
    child: &DirChild,
    excluded: &BTreeSet<&str>,
) -> Result<TreeBytes, StorageCommandError> {
    let mut tree = TreeBytes::default();
    if child.is_link {
        tree.links.push(child.relative.clone());
    } else if child.is_dir {
        tree.add(compute_tree_bytes(repo_root, &child.relative, excluded)?);
    } else if child.is_file {
        tree.bytes = child.len;
    }
    Ok(tree)
}

/// Sum of regular file lengths under `repo_root/prefix` (a file or a directory), skipping the
/// `excluded` relative paths below it and never following links (each one is listed). Missing = 0.
fn compute_tree_bytes(
    repo_root: &Path,
    prefix: &str,
    excluded: &BTreeSet<&str>,
) -> Result<TreeBytes, StorageCommandError> {
    let mut tree = TreeBytes::default();
    let start = match locate_measure_root(repo_root, prefix)? {
        MeasureRoot::Missing => return Ok(tree),
        MeasureRoot::Link => {
            tree.links.push(prefix.to_string());
            return Ok(tree);
        }
        MeasureRoot::File(len) => {
            tree.bytes = len;
            return Ok(tree);
        }
        MeasureRoot::Dir(path) => path,
    };
    let mut pending: Vec<(PathBuf, String)> = vec![(start, prefix.to_string())];
    while let Some((dir, relative)) = pending.pop() {
        for child in read_dir_children(&dir, &relative)? {
            if excluded.contains(child.relative.as_str()) {
                continue;
            }
            if child.is_link {
                tree.links.push(child.relative);
            } else if child.is_dir {
                pending.push((child.path, child.relative));
            } else if child.is_file {
                tree.bytes = tree.bytes.saturating_add(child.len);
            }
        }
    }
    Ok(tree)
}

fn read_metadata_if_present(path: &Path) -> Result<Option<std::fs::Metadata>, StorageCommandError> {
    match std::fs::symlink_metadata(path) {
        Ok(metadata) => Ok(Some(metadata)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(StorageCommandError::io(path)(e)),
    }
}
