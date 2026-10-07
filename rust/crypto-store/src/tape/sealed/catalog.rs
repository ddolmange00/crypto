//! Bounded, owner-bound catalog and exact-original deduplication.
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::Read;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::encode_canonical;

use super::{Catalog, HourSeal, SealedTapeLimits, TAPE_CATALOG_FILE, hour_path, hour_ready_at};
use crate::retention::durable::{compute_file_sha256, write_file_atomic};
use crate::tape::{MAX_SEGMENT_INDEX, SegmentId, TapeError, TapePrefix, list_segments};

const CATALOG_FORMAT: u32 = 1;
pub(crate) type TapeLayout = (Vec<(SegmentId, PathBuf)>, BTreeMap<PathBuf, HourSeal>);
pub(crate) type ComposedLayout = (
    Vec<(SegmentId, PathBuf)>,
    BTreeMap<PathBuf, HourSeal>,
    Option<SegmentId>,
);
type CatalogEntry<'a> = (SegmentId, PathBuf, &'a HourSeal, bool);

pub(crate) fn owned_roots(active: &Path, sealed: &Path) -> Result<(PathBuf, PathBuf), TapeError> {
    let active = fs::canonicalize(active).map_err(TapeError::io(active))?;
    let sealed = fs::canonicalize(sealed).map_err(TapeError::io(sealed))?;
    if !active.is_dir()
        || !sealed.is_dir()
        || active.starts_with(&sealed)
        || sealed.starts_with(&active)
    {
        return Err(TapeError::Policy(
            "active and sealed Tape roots must be separate directories".into(),
        ));
    }
    Ok((active, sealed))
}

/// Reject any existing path component that resolves outside the supplied owner root. Catalog
/// paths are derived from validated hours/segment numbers, never accepted from metadata.
pub(super) fn check_owned(root: &Path, path: &Path) -> Result<(), TapeError> {
    let relative = path
        .strip_prefix(root)
        .map_err(|_| TapeError::corrupt(path, "path outside Tape owner"))?;
    let mut current = root.to_path_buf();
    for component in relative.components() {
        if !matches!(component, std::path::Component::Normal(_)) {
            return Err(TapeError::corrupt(path, "non-normal Tape path component"));
        }
        current.push(component);
        match fs::symlink_metadata(&current) {
            Ok(metadata) => {
                let resolved = fs::canonicalize(&current).map_err(TapeError::io(&current))?;
                if metadata.file_type().is_symlink() || !resolved.starts_with(root) {
                    return Err(TapeError::corrupt(
                        path,
                        "Tape path traverses a link or escapes its owner",
                    ));
                }
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => break,
            Err(error) => return Err(TapeError::io(&current)(error)),
        }
    }
    Ok(())
}

pub(super) fn load_catalog(
    active: &Path,
    sealed: &Path,
    limits: &SealedTapeLimits,
) -> Result<Catalog, TapeError> {
    limits.validate()?;
    let (active, sealed) = owned_roots(active, sealed)?;
    let path = sealed.join(TAPE_CATALOG_FILE);
    check_owned(&sealed, &path)?;
    load_catalog_at(&active, &sealed, &path, limits, false)
}

/// Pure immutable-origin validation, with a separately confined physical read location.
pub(super) fn load_catalog_at(
    active: &Path,
    sealed: &Path,
    path: &Path,
    limits: &SealedTapeLimits,
    required: bool,
) -> Result<Catalog, TapeError> {
    limits.validate()?;
    let catalog = match File::open(path) {
        Ok(file) => {
            let limit = limits
                .max_catalog_bytes
                .checked_add(1)
                .ok_or_else(|| TapeError::Policy("catalog byte bound overflows".into()))?;
            let mut bytes = Vec::new();
            file.take(limit)
                .read_to_end(&mut bytes)
                .map_err(TapeError::io(path))?;
            if bytes.len() as u64 > limits.max_catalog_bytes {
                return Err(TapeError::corrupt(path, "catalog exceeds its byte bound"));
            }
            serde_json::from_slice(&bytes).map_err(|e| TapeError::corrupt(path, e.to_string()))?
        }
        Err(error) if error.kind() == std::io::ErrorKind::NotFound && !required => Catalog {
            format: CATALOG_FORMAT,
            active_root: active.to_path_buf(),
            sealed_root: sealed.to_path_buf(),
            hours: Vec::new(),
            parts: Vec::new(),
            archive: None,
        },
        Err(error) => return Err(TapeError::io(path)(error)),
    };
    if !matches!(catalog.format, 1..=3)
        || (catalog.format != 3 && catalog.archive.is_some())
        || (catalog.format == 3 && catalog.archive.is_none())
        || (catalog.format == 1 && !catalog.parts.is_empty())
        || catalog.active_root != active
        || catalog.sealed_root != sealed
    {
        return Err(TapeError::corrupt(
            path,
            "catalog format or Tape ownership differs",
        ));
    }
    validate_catalog(&catalog, limits)?;
    Ok(catalog)
}

pub(super) fn catalog_bytes(
    catalog: &Catalog,
    limits: &SealedTapeLimits,
) -> Result<Vec<u8>, TapeError> {
    validate_catalog(catalog, limits)?;
    let mut value = serde_json::to_value(catalog).map_err(|e| TapeError::Policy(e.to_string()))?;
    // The existing hour/part workers share this canonical publisher. Optional archive authority
    // must survive their legacy format assignment without altering either certificate wire.
    if catalog.archive.is_some() {
        value["format"] = serde_json::json!(3);
    }
    let bytes = encode_canonical(&value).map_err(|e| TapeError::Policy(e.to_string()))?;
    if bytes.len() as u64 > limits.max_catalog_bytes {
        return Err(TapeError::Policy(
            "catalog publication exceeds its byte bound".into(),
        ));
    }
    Ok(bytes)
}

pub(super) fn publish_catalog(catalog: &Catalog, bytes: &[u8]) -> Result<(), TapeError> {
    let path = catalog.sealed_root.join(TAPE_CATALOG_FILE);
    check_owned(&catalog.sealed_root, &path)?;
    check_owned(
        &catalog.sealed_root,
        &crate::retention::durable::temp_path_of(&path),
    )?;
    write_file_atomic(&path, bytes).map_err(|e| TapeError::Policy(e.to_string()))
}

fn is_digest(text: &str) -> bool {
    text.len() == 64
        && text
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn is_date_directory(name: &str) -> bool {
    let Some(date) = name.strip_prefix("date=") else {
        return false;
    };
    if date.len() != 10 || date.as_bytes()[4] != b'-' || date.as_bytes()[7] != b'-' {
        return false;
    }
    let (Ok(year), Ok(month), Ok(day)) = (
        date[..4].parse::<i64>(),
        date[5..7].parse::<u32>(),
        date[8..].parse::<u32>(),
    ) else {
        return false;
    };
    crypto_domain::time::days_from_civil(year, month, day).is_ok()
}

pub(super) fn entries(catalog: &Catalog) -> Result<Vec<CatalogEntry<'_>>, TapeError> {
    let mut entries = Vec::new();
    for hour in &catalog.hours {
        entries.push((hour.id(), hour.path(&catalog.sealed_root)?, hour, true));
    }
    for part in &catalog.parts {
        entries.push((
            part.certificate.id(),
            part.path(&catalog.sealed_root)?,
            &part.certificate,
            part.hour_complete,
        ));
    }
    entries.sort_by_key(|(id, _, _, _)| *id);
    Ok(entries)
}

pub(super) fn tail(catalog: &Catalog) -> Result<(u64, TapePrefix), TapeError> {
    Ok(entries(catalog)?
        .last()
        .map_or((0, TapePrefix::new(1)?), |(_, _, c, _)| {
            (c.last_seq, c.prefix_after)
        }))
}

pub(super) fn last_complete_hour(catalog: &Catalog) -> Result<Option<SegmentId>, TapeError> {
    Ok(entries(catalog)?
        .into_iter()
        .filter(|(_, _, _, complete)| *complete)
        .map(|(id, _, _, _)| id)
        .max())
}

fn validate_catalog(catalog: &Catalog, limits: &SealedTapeLimits) -> Result<(), TapeError> {
    let path = catalog.sealed_root.join(TAPE_CATALOG_FILE);
    if catalog
        .hours
        .len()
        .checked_add(catalog.parts.len())
        .is_none_or(|n| n > limits.max_catalog_hours)
    {
        return Err(TapeError::corrupt(&path, "catalog exceeds its hour bound"));
    }
    let mut last_id = None;
    let mut last_seq = 0_u64;
    let mut prefix = TapePrefix::new(1)?;
    let mut last_complete = true;
    let legacy: BTreeSet<_> = catalog.hours.iter().map(|h| (h.day, h.hour)).collect();
    if legacy.len() != catalog.hours.len()
        || catalog.hours.windows(2).any(|w| w[0].id() >= w[1].id())
        || catalog
            .parts
            .windows(2)
            .any(|w| w[0].certificate.id() >= w[1].certificate.id())
        || catalog
            .parts
            .iter()
            .any(|p| legacy.contains(&(p.certificate.day, p.certificate.hour)))
    {
        return Err(TapeError::corrupt(
            &path,
            "mixed, duplicate or unordered Tape certificates",
        ));
    }
    for (_, _, entry, complete) in entries(catalog)? {
        let id = entry.id();
        let day = id.day_dir()?;
        let source_bytes = entry
            .sources
            .iter()
            .try_fold(0_u64, |total, s| total.checked_add(s.bytes));
        let valid_sources = !entry.sources.is_empty()
            && entry.sources.len() <= limits.max_sources_per_hour
            && entry
                .sources
                .iter()
                .all(|s| s.segment <= MAX_SEGMENT_INDEX && s.bytes > 0 && is_digest(&s.sha256))
            && entry
                .sources
                .windows(2)
                .all(|pair| pair[0].segment < pair[1].segment);
        if id.hour >= 24
            || day.len() != 8
            || !day.bytes().all(|b| b.is_ascii_digit())
            || last_id.is_some_and(|last: SegmentId| {
                last >= id
                    || (last.is_same_hour(&id)
                        && (last_complete
                            || entry.sources.first().is_none_or(|s| s.segment <= last.seg)))
                    || (!last.is_same_hour(&id) && !last_complete)
            })
            || entry.first_seq != last_seq.saturating_add(1)
            || entry.last_seq > i64::MAX as u64
            || entry
                .last_seq
                .checked_sub(entry.first_seq)
                .and_then(|n| n.checked_add(1))
                != Some(entry.rows)
            || entry.rows == 0
            || entry.rows > limits.max_rows_per_hour
            || !valid_sources
            || source_bytes.is_none_or(|n| n > limits.max_source_bytes_per_hour)
            || entry.parquet_bytes == 0
            || entry.parquet_bytes > limits.max_parquet_bytes_per_hour
            || !is_digest(&entry.logical_hash)
            || !is_digest(&entry.parquet_sha256)
            || entry.prefix_before != prefix
            || entry.prefix_after.first_seq != 1
            || entry.sealed_at < hour_ready_at(id)?
        {
            return Err(TapeError::corrupt(
                &path,
                "invalid, overlapping, discontinuous or out-of-bound hour certificate",
            ));
        }
        last_id = Some(id);
        last_seq = entry.last_seq;
        prefix = entry.prefix_after;
        last_complete = complete;
    }
    super::archive::validate_binding_metadata(catalog, limits)?;
    Ok(())
}

/// No unpublished Parquet is silently consumed. A completed copy whose catalog publish was
/// interrupted may only be adopted by retrying that exact seal after rechecking its originals.
pub(super) fn validate_files(
    catalog: &Catalog,
    adopting: Option<SegmentId>,
) -> Result<(), TapeError> {
    validate_files_at(
        catalog,
        adopting
            .map(|id| hour_path(&catalog.sealed_root, id))
            .transpose()?
            .as_deref(),
    )
}

pub(super) fn validate_files_at(
    catalog: &Catalog,
    adopting: Option<&Path>,
) -> Result<(), TapeError> {
    validate_files_in(catalog, &catalog.sealed_root, adopting)
}

pub(super) fn validate_files_in(
    catalog: &Catalog,
    root: &Path,
    adopting: Option<&Path>,
) -> Result<(), TapeError> {
    let expected: BTreeSet<PathBuf> = entries(catalog)?
        .into_iter()
        .map(|(_, path, _, _)| map_sealed_path(catalog, root, &path))
        .collect::<Result<_, _>>()?;
    for entry in fs::read_dir(root).map_err(TapeError::io(root))? {
        let entry = entry.map_err(TapeError::io(root))?;
        let path = entry.path();
        check_owned(root, &path)?;
        let name = entry.file_name();
        if name == TAPE_CATALOG_FILE || name == format!("{TAPE_CATALOG_FILE}.tmp").as_str() {
            continue;
        }
        if !entry.file_type().map_err(TapeError::io(&path))?.is_dir()
            || !is_date_directory(&name.to_string_lossy())
        {
            return Err(TapeError::corrupt(
                &path,
                "unexpected entry under sealed Tape owner",
            ));
        }
        for file in fs::read_dir(&path).map_err(TapeError::io(&path))? {
            let file = file.map_err(TapeError::io(&path))?;
            let file_path = file.path();
            check_owned(root, &file_path)?;
            let temporary = file_path
                .file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| {
                    name.strip_prefix("hour=")
                        .and_then(|n| n.strip_suffix(".parquet.tmp"))
                        .is_some_and(|hour| {
                            let (hour, part) = hour
                                .split_once("-part=")
                                .map_or((hour, None), |(h, p)| (h, Some(p)));
                            hour.len() == 2
                                && hour.parse::<u8>().is_ok_and(|h| h < 24)
                                && part.is_none_or(|p| {
                                    p.len() == 4
                                        && p.parse::<u16>().is_ok_and(|p| p <= MAX_SEGMENT_INDEX)
                                })
                        })
                });
            if !file
                .file_type()
                .map_err(TapeError::io(&file_path))?
                .is_file()
                || !(expected.contains(&file_path)
                    || adopting == Some(file_path.as_path())
                    || temporary)
            {
                return Err(TapeError::corrupt(
                    &file_path,
                    "unpublished or unexpected sealed Tape file",
                ));
            }
        }
    }
    Ok(())
}

pub(crate) fn read_layout(
    active: &Path,
    sealed: &Path,
    limits: &SealedTapeLimits,
) -> Result<ComposedLayout, TapeError> {
    let catalog = load_catalog(active, sealed, limits)?;
    if catalog.archive.is_some() {
        return Err(TapeError::Policy(
            "Tape archive catalog requires an explicit original archive owner".into(),
        ));
    }
    validate_files(&catalog, None)?;
    let (segments, certificates) = layout_from_catalog(&catalog)?;
    Ok((segments, certificates, last_complete_hour(&catalog)?))
}

pub(super) fn layout_from_catalog(catalog: &Catalog) -> Result<TapeLayout, TapeError> {
    layout_from_catalog_at(catalog, &catalog.active_root, &catalog.sealed_root)
}

pub(super) fn map_sealed_path(
    catalog: &Catalog,
    physical_root: &Path,
    origin_path: &Path,
) -> Result<PathBuf, TapeError> {
    origin_path
        .strip_prefix(&catalog.sealed_root)
        .map(|tail| physical_root.join(tail))
        .map_err(|_| TapeError::corrupt(origin_path, "derived sealed path differs from origin"))
}

pub(super) fn layout_from_catalog_at(
    catalog: &Catalog,
    active_root: &Path,
    sealed_root: &Path,
) -> Result<TapeLayout, TapeError> {
    let mut sources = Vec::new();
    let mut certificates = BTreeMap::new();
    let hours: BTreeMap<_, _> = catalog
        .hours
        .iter()
        .map(|hour| ((hour.day, hour.hour), hour))
        .collect();
    let mut certified_sources = BTreeMap::new();
    let all_entries = entries(catalog)?;
    let last_by_hour: BTreeMap<_, _> = all_entries
        .iter()
        .map(|(id, _, _, complete)| ((id.day, id.hour), (*id, *complete)))
        .collect();
    for (id, path, entry, _) in all_entries {
        let path = map_sealed_path(catalog, sealed_root, &path)?;
        check_owned(sealed_root, &path)?;
        sources.push((id, path.clone()));
        certificates.insert(path, entry.clone());
        for source in &entry.sources {
            if certified_sources
                .insert((entry.day, entry.hour, source.segment), source)
                .is_some()
            {
                return Err(TapeError::corrupt(
                    &catalog.sealed_root,
                    "source covered by multiple certificates",
                ));
            }
        }
    }
    for (id, path) in list_segments(active_root)? {
        check_owned(active_root, &path)?;
        if let Some(source) = certified_sources.get(&(id.day, id.hour, id.seg)) {
            if fs::metadata(&path).map_err(TapeError::io(&path))?.len() != source.bytes {
                return Err(TapeError::corrupt(
                    &path,
                    "active original byte count changed",
                ));
            }
            let (sha, bytes) =
                compute_file_sha256(&path).map_err(|e| TapeError::corrupt(&path, e.to_string()))?;
            if sha != source.sha256 || bytes != source.bytes {
                return Err(TapeError::corrupt(
                    &path,
                    "active original differs from its hour certificate",
                ));
            }
        } else if hours.contains_key(&(id.day, id.hour))
            || last_by_hour
                .get(&(id.day, id.hour))
                .is_some_and(|(last, complete)| id <= *last || *complete)
        {
            return Err(TapeError::corrupt(
                &path,
                "uncertified active overlap with sealed hour/part",
            ));
        } else {
            sources.push((id, path));
        }
    }
    sources.sort();
    Ok((sources, certificates))
}

/// Hourly maintenance under an already authenticated writer does not reread its whole sealed
/// history. It verifies the complete remaining active suffix against that writer's full prefix.
/// Reopen/recovery always uses `layout_from_catalog` and hashes every retained original.
pub(super) fn unsealed_segments(catalog: &Catalog) -> Result<Vec<(SegmentId, PathBuf)>, TapeError> {
    let all_entries = entries(catalog)?;
    let last = all_entries.last().map(|(id, _, _, _)| *id);
    let mut certified = BTreeMap::new();
    for (_, _, entry, _) in all_entries {
        for source in &entry.sources {
            certified.insert((entry.day, entry.hour, source.segment), source);
        }
    }
    let mut out = Vec::new();
    for (id, path) in list_segments(&catalog.active_root)? {
        check_owned(&catalog.active_root, &path)?;
        if let Some(source) = certified.get(&(id.day, id.hour, id.seg)) {
            if fs::metadata(&path).map_err(TapeError::io(&path))?.len() != source.bytes {
                return Err(TapeError::corrupt(&path, "retained original size changed"));
            }
        } else if last.is_none_or(|last| id > last) {
            out.push((id, path));
        } else {
            return Err(TapeError::corrupt(
                &path,
                "uncertified active overlap with sealed prefix",
            ));
        }
    }
    Ok(out)
}
