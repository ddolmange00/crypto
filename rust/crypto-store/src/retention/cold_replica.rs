//! Read-only, caller-pinned replica receipt. Origin identity is never rewritten.
//! This proves a confined file replica, not a native checkpoint/ledger restore or retirement.
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::Read;
use std::marker::PhantomData;
use std::path::{Component, Path, PathBuf};

use crypto_domain::canonical::{encode_canonical, encode_hex};
use serde::de::{DeserializeSeed, Error, IgnoredAny, MapAccess, SeqAccess, Visitor};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::budget::validate_storage_budget;
use super::durable::HashingReader;
use super::{FreeSpaceProbe, Preflight, RetentionError};
use crate::lake::ZoneCap;

pub const COLD_REPLICA_FORMAT: &str = "crypto.v3.cold_replica.v1";
pub const COLD_REPLICA_FILE: &str = "_cold_replica.json";

/// Disjoint immutable owner root mapped to a normal relative directory in the approved root.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ColdReplicaRoot {
    pub origin_root: PathBuf,
    pub replica_path: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ColdReplicaFile {
    /// Index in the ordered roots, not another source/sequence authority.
    pub root: usize,
    pub path: String,
    pub bytes: u64,
    pub sha256: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ColdReplicaReceipt {
    pub format: String,
    pub roots: Vec<ColdReplicaRoot>,
    pub files: Vec<ColdReplicaFile>,
}

struct BoundedVecSeed<T> {
    limit: usize,
    value: PhantomData<T>,
}

impl<'de, T: Deserialize<'de>> DeserializeSeed<'de> for BoundedVecSeed<T> {
    type Value = Vec<T>;
    fn deserialize<D: serde::Deserializer<'de>>(self, decoder: D) -> Result<Self::Value, D::Error> {
        decoder.deserialize_seq(self)
    }
}

impl<'de, T: Deserialize<'de>> Visitor<'de> for BoundedVecSeed<T> {
    type Value = Vec<T>;
    fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("caller-bounded cold replica sequence")
    }
    fn visit_seq<A: SeqAccess<'de>>(self, mut sequence: A) -> Result<Self::Value, A::Error> {
        // Do not reserve from a wire size hint or decode an excess DTO before the count fence.
        let mut values = Vec::new();
        while values.len() < self.limit {
            let Some(value) = sequence.next_element()? else {
                return Ok(values);
            };
            values.push(value);
        }
        if sequence.next_element::<IgnoredAny>()?.is_some() {
            return Err(A::Error::custom(
                "cold replica exceeds caller sequence count",
            ));
        }
        Ok(values)
    }
}

struct ReceiptSeed {
    roots: usize,
    files: usize,
}

impl<'de> DeserializeSeed<'de> for ReceiptSeed {
    type Value = ColdReplicaReceipt;
    fn deserialize<D: serde::Deserializer<'de>>(self, decoder: D) -> Result<Self::Value, D::Error> {
        decoder.deserialize_map(self)
    }
}

impl<'de> Visitor<'de> for ReceiptSeed {
    type Value = ColdReplicaReceipt;
    fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("canonical bounded cold replica receipt")
    }
    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let mut format: Option<String> = None;
        let mut roots: Option<Vec<ColdReplicaRoot>> = None;
        let mut files: Option<Vec<ColdReplicaFile>> = None;
        while let Some(field) = map.next_key::<String>()? {
            match field.as_str() {
                "format" if format.is_none() => format = Some(map.next_value()?),
                "roots" if roots.is_none() => {
                    roots = Some(map.next_value_seed(BoundedVecSeed {
                        limit: self.roots,
                        value: PhantomData,
                    })?)
                }
                "files" if files.is_none() => {
                    files = Some(map.next_value_seed(BoundedVecSeed {
                        limit: self.files,
                        value: PhantomData,
                    })?)
                }
                "format" | "roots" | "files" => {
                    return Err(A::Error::custom("duplicate cold replica receipt field"));
                }
                _ => {
                    return Err(A::Error::unknown_field(
                        &field,
                        &["format", "roots", "files"],
                    ));
                }
            }
        }
        Ok(ColdReplicaReceipt {
            format: format.ok_or_else(|| A::Error::missing_field("format"))?,
            roots: roots.ok_or_else(|| A::Error::missing_field("roots"))?,
            files: files.ok_or_else(|| A::Error::missing_field("files"))?,
        })
    }
}

/// Existing caller policy supplies every bound. No reader defaults or new storage budget.
/// Read-only preflight plans zero writes and retains the caller's minimum-free fence.
pub struct ColdReplicaBudget<'a> {
    pub max_receipt_bytes: u64,
    pub max_files: usize,
    pub max_file_bytes: u64,
    pub max_text_bytes: usize,
    pub zone: &'a ZoneCap,
    pub preflight: &'a Preflight,
    pub free_space: &'a dyn FreeSpaceProbe,
}

struct CheckedFile {
    bytes: u64,
    sha256: String,
}

/// Constructed only after pinned canonical receipt, exact inventory and file SHA/bytes checks.
/// Public consumers cannot add paths or grant source removal through this value.
pub struct CheckedColdReplica {
    root: PathBuf,
    receipt_sha256: String,
    receipt_bytes: u64,
    roots: BTreeMap<PathBuf, PathBuf>,
    files: BTreeMap<PathBuf, CheckedFile>,
    directories: BTreeSet<PathBuf>,
    total_bytes: u64,
}

fn invalid(reason: impl Into<String>) -> RetentionError {
    RetentionError::InvalidRequest(reason.into())
}

fn digest(text: &str) -> bool {
    text.len() == 64
        && text
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn relative(text: &str) -> Result<PathBuf, RetentionError> {
    let path = Path::new(text);
    if text.is_empty()
        || text.contains('\\')
        || text.contains(':')
        || path
            .components()
            .any(|c| !matches!(c, Component::Normal(_)))
        || path
            .components()
            .map(|c| c.as_os_str().to_string_lossy())
            .collect::<Vec<_>>()
            .join("/")
            != text
    {
        return Err(invalid("cold replica path is not normal relative UTF-8"));
    }
    Ok(path.to_path_buf())
}

fn has_dot_components(path: &Path) -> bool {
    // Components normalizes internal `.`; inspect the caller's spelling first.
    path.as_os_str()
        .as_encoded_bytes()
        .split(|byte| *byte == b'/' || (cfg!(windows) && *byte == b'\\'))
        .any(|part| part == b"." || part == b"..")
}

fn check_path(root: &Path, path: &Path) -> Result<(), RetentionError> {
    let tail = path
        .strip_prefix(root)
        .map_err(|_| invalid("cold replica escapes owner"))?;
    let mut current = root.to_path_buf();
    for component in tail.components() {
        if !matches!(component, Component::Normal(_)) {
            return Err(invalid("non-normal cold replica path"));
        }
        current.push(component);
        let metadata = fs::symlink_metadata(&current).map_err(RetentionError::io(&current))?;
        let resolved = fs::canonicalize(&current).map_err(RetentionError::io(&current))?;
        if metadata.file_type().is_symlink() || !resolved.starts_with(root) {
            return Err(invalid("cold replica link or owner escape"));
        }
    }
    Ok(())
}

impl CheckedColdReplica {
    /// `expected_origins` and `expected_receipt_sha256` come from the caller's immutable
    /// bundle authority. Neither is inferred from replica contents or from available hot files.
    pub fn read(
        approved_root: &Path,
        expected_origins: &[PathBuf],
        expected_receipt_sha256: &str,
        budget: &ColdReplicaBudget<'_>,
    ) -> Result<Self, RetentionError> {
        if budget.max_receipt_bytes == 0
            || budget.max_receipt_bytes == u64::MAX
            || budget.max_files == 0
            || budget.max_file_bytes == 0
            || budget.max_file_bytes == u64::MAX
            || budget.max_text_bytes == 0
            || budget.zone.cap_bytes == 0
            || !digest(expected_receipt_sha256)
            || expected_origins.is_empty()
            || expected_origins.len() > budget.max_files
        {
            return Err(invalid("invalid caller cold replica budget or identity"));
        }
        let root = fs::canonicalize(approved_root).map_err(RetentionError::io(approved_root))?;
        if !root.is_dir() {
            return Err(invalid("approved cold replica root is not a directory"));
        }
        validate_storage_budget(budget.free_space, &root, budget.preflight, 0)?;
        let receipt_path = root.join(COLD_REPLICA_FILE);
        check_path(&root, &receipt_path)?;
        let mut bytes = Vec::new();
        File::open(&receipt_path)
            .map_err(RetentionError::io(&receipt_path))?
            .take(budget.max_receipt_bytes + 1)
            .read_to_end(&mut bytes)
            .map_err(RetentionError::io(&receipt_path))?;
        if bytes.len() as u64 > budget.max_receipt_bytes
            || encode_hex(&Sha256::digest(&bytes)) != expected_receipt_sha256
        {
            return Err(invalid("cold replica receipt SHA/byte bound differs"));
        }
        let mut decoder = serde_json::Deserializer::from_slice(&bytes);
        let receipt = ReceiptSeed {
            roots: expected_origins.len(),
            files: budget.max_files,
        }
        .deserialize(&mut decoder)?;
        decoder.end()?;
        let canonical = encode_canonical(&serde_json::to_value(&receipt)?)?;
        if canonical != bytes
            || receipt.format != COLD_REPLICA_FORMAT
            || receipt.roots.len() != expected_origins.len()
            || receipt.files.len() > budget.max_files
            || receipt.files.is_empty()
        {
            return Err(invalid("invalid canonical bounded cold replica receipt"));
        }
        let mut checked = Self {
            root,
            receipt_sha256: expected_receipt_sha256.into(),
            receipt_bytes: bytes.len() as u64,
            roots: BTreeMap::new(),
            files: BTreeMap::new(),
            directories: BTreeSet::new(),
            total_bytes: bytes.len() as u64,
        };
        let mut text_bytes = receipt.format.len();
        let mut physical_roots = Vec::new();
        for (mapping, expected) in receipt.roots.iter().zip(expected_origins) {
            if &mapping.origin_root != expected
                || !expected.is_absolute()
                || has_dot_components(expected)
                || expected
                    .components()
                    .any(|c| matches!(c, Component::ParentDir | Component::CurDir))
                || checked
                    .roots
                    .keys()
                    .any(|r| r.starts_with(expected) || expected.starts_with(r))
            {
                return Err(invalid("cold replica immutable origin differs or overlaps"));
            }
            let physical = checked.root.join(relative(&mapping.replica_path)?);
            check_path(&checked.root, &physical)?;
            let physical = fs::canonicalize(&physical).map_err(RetentionError::io(&physical))?;
            if !physical.is_dir()
                || physical == checked.root
                || physical_roots
                    .iter()
                    .any(|r: &PathBuf| r.starts_with(&physical) || physical.starts_with(r))
                || expected_origins
                    .iter()
                    .any(|r| r.starts_with(&physical) || physical.starts_with(r))
            {
                return Err(invalid("cold replica roots overlap or reuse an origin"));
            }
            checked.add_directories(&physical)?;
            let origin_text = expected
                .to_str()
                .ok_or_else(|| invalid("cold origin is not UTF-8"))?;
            text_bytes = text_bytes
                .checked_add(origin_text.len())
                .and_then(|n| n.checked_add(mapping.replica_path.len()))
                .ok_or_else(|| invalid("cold replica text size overflow"))?;
            physical_roots.push(physical.clone());
            checked.roots.insert(expected.clone(), physical);
        }
        for file in receipt.files {
            let owner = physical_roots
                .get(file.root)
                .ok_or_else(|| invalid("cold replica file has no root"))?;
            let path = owner.join(relative(&file.path)?);
            if file.bytes > budget.max_file_bytes || !digest(&file.sha256) {
                return Err(invalid(
                    "cold replica file exceeds owner bytes or has invalid SHA",
                ));
            }
            check_path(&checked.root, &path)?;
            let path = fs::canonicalize(&path).map_err(RetentionError::io(&path))?;
            if !path.is_file() || checked.files.contains_key(&path) {
                return Err(invalid("cold replica duplicate/overlapping file"));
            }
            checked.add_directories(path.parent().ok_or_else(|| invalid("cold file parent"))?)?;
            checked.total_bytes = checked
                .total_bytes
                .checked_add(file.bytes)
                .ok_or_else(|| invalid("cold replica total bytes overflow"))?;
            text_bytes = text_bytes
                .checked_add(file.path.len())
                .and_then(|n| n.checked_add(file.sha256.len()))
                .ok_or_else(|| invalid("cold replica text size overflow"))?;
            if text_bytes > budget.max_text_bytes || checked.total_bytes > budget.zone.cap_bytes {
                return Err(invalid("cold replica exceeds caller text/zone bound"));
            }
            checked.files.insert(
                path,
                CheckedFile {
                    bytes: file.bytes,
                    sha256: file.sha256,
                },
            );
        }
        if text_bytes > budget.max_text_bytes || checked.total_bytes > budget.zone.cap_bytes {
            return Err(invalid("cold replica exceeds caller text/zone bound"));
        }
        checked.validate_files()?;
        Ok(checked)
    }

    pub fn receipt_sha256(&self) -> &str {
        &self.receipt_sha256
    }
    pub fn total_bytes(&self) -> u64 {
        self.total_bytes
    }

    /// Locate an explicitly mapped anchor or a directory evidenced by receipted file paths.
    /// This grants no authority to read arbitrary children; use `read_file` for file membership
    /// and retain the native reader's pointer/digest/chain validation.
    pub fn read_root(&self, origin: &Path) -> Result<PathBuf, RetentionError> {
        let path = self.map_origin_path(origin)?;
        if !self.directories.contains(&path) {
            return Err(invalid("cold replica directory is unreceipted"));
        }
        check_path(&self.root, &path)?;
        let canonical = fs::canonicalize(&path).map_err(RetentionError::io(&path))?;
        if canonical != path || !canonical.is_dir() {
            return Err(invalid(
                "cold replica directory changed or aliases another path",
            ));
        }
        Ok(canonical)
    }

    /// Map a full immutable origin file path and recheck its receipted exact SHA/bytes.
    /// No original directory is probed and no hot-file fallback is used.
    pub fn read_file(&self, origin: &Path) -> Result<PathBuf, RetentionError> {
        let path = self.map_origin_path(origin)?;
        self.validate_file(&path)?;
        Ok(path)
    }

    fn map_origin_path(&self, origin: &Path) -> Result<PathBuf, RetentionError> {
        if !origin.is_absolute() {
            return Err(invalid("cold replica origin must be absolute"));
        }
        if has_dot_components(origin) {
            return Err(invalid("non-normal cold replica descendant"));
        }
        let mut anchors = self
            .roots
            .iter()
            .filter(|(root, _)| origin.starts_with(root));
        let (anchor, physical) = anchors
            .next()
            .ok_or_else(|| invalid("cold replica lacks requested immutable origin root"))?;
        if anchors.next().is_some() {
            return Err(invalid("cold replica origin has ambiguous anchors"));
        }
        let tail = origin
            .strip_prefix(anchor)
            .map_err(|_| invalid("cold replica origin differs"))?;
        if tail
            .components()
            .any(|c| !matches!(c, Component::Normal(_)))
        {
            return Err(invalid("non-normal cold replica descendant"));
        }
        Ok(physical.join(tail))
    }

    fn add_directories(&mut self, path: &Path) -> Result<(), RetentionError> {
        let mut cursor = path;
        while cursor != self.root {
            if !cursor.starts_with(&self.root) {
                return Err(invalid("cold directory escapes owner"));
            }
            self.directories.insert(cursor.to_path_buf());
            cursor = cursor
                .parent()
                .ok_or_else(|| invalid("cold directory parent"))?;
        }
        Ok(())
    }

    fn validate_file(&self, path: &Path) -> Result<(), RetentionError> {
        let expected = self
            .files
            .get(path)
            .ok_or_else(|| invalid("cold replica file is unreceipted"))?;
        check_path(&self.root, path)?;
        if fs::metadata(path).map_err(RetentionError::io(path))?.len() != expected.bytes {
            return Err(invalid("cold replica file byte count differs"));
        }
        let mut reader = HashingReader::new(
            File::open(path)
                .map_err(RetentionError::io(path))?
                .take(expected.bytes + 1),
        );
        let (hash, bytes) = reader.finish().map_err(RetentionError::io(path))?;
        if bytes != expected.bytes || encode_hex(&hash) != expected.sha256 {
            return Err(invalid("cold replica file SHA/bytes differ"));
        }
        Ok(())
    }

    /// Recheck exact physical inventory at reader composition; no fallback to original files.
    pub(crate) fn validate_files(&self) -> Result<(), RetentionError> {
        let mut pending = vec![self.root.clone()];
        let mut seen_files = BTreeSet::new();
        let mut seen_directories = BTreeSet::new();
        let mut receipt_seen = false;
        while let Some(directory) = pending.pop() {
            for entry in fs::read_dir(&directory).map_err(RetentionError::io(&directory))? {
                let entry = entry.map_err(RetentionError::io(&directory))?;
                let path = entry.path();
                check_path(&self.root, &path)?;
                let kind = entry.file_type().map_err(RetentionError::io(&path))?;
                if path == self.root.join(COLD_REPLICA_FILE) {
                    receipt_seen = true;
                    if !kind.is_file()
                        || fs::metadata(&path)
                            .map_err(RetentionError::io(&path))?
                            .len()
                            != self.receipt_bytes
                    {
                        return Err(invalid("cold receipt changed"));
                    }
                    let mut reader = HashingReader::new(
                        File::open(&path)
                            .map_err(RetentionError::io(&path))?
                            .take(self.receipt_bytes + 1),
                    );
                    let (hash, bytes) = reader.finish().map_err(RetentionError::io(&path))?;
                    if bytes != self.receipt_bytes || encode_hex(&hash) != self.receipt_sha256 {
                        return Err(invalid("cold receipt changed"));
                    }
                } else if kind.is_dir()
                    && self.directories.contains(&path)
                    && seen_directories.insert(path.clone())
                {
                    pending.push(path);
                } else if kind.is_file()
                    && self.files.contains_key(&path)
                    && seen_files.insert(path.clone())
                {
                    self.validate_file(&path)?;
                } else {
                    return Err(invalid(
                        "cold replica has extra, aliased or unexpected entry",
                    ));
                }
            }
        }
        if !receipt_seen
            || seen_files.len() != self.files.len()
            || seen_directories.len() != self.directories.len()
        {
            return Err(invalid(
                "cold replica is missing a receipted file/directory",
            ));
        }
        Ok(())
    }
}
