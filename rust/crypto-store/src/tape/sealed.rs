//! Certified hourly copies. Originals are retained; publication never authorizes removal.
use std::path::{Path, PathBuf};

use crypto_domain::num::{Dur, Ts};
use serde::{Deserialize, Serialize};

use super::{SegmentId, TapeError, TapePrefix};
use crate::lake::ZoneCap;
use crate::retention::{ArchiveBounds, FreeSpaceProbe, Preflight};

pub(crate) mod archive;
pub(crate) mod catalog;
mod copy;
mod cursor;
mod io;
mod job;
mod part;
pub(crate) mod space;

pub use io::TapeSealIo;
pub(crate) use job::{SealToken, WriterIdentity};
pub use job::{
    TapeSealCompletion, TapeSealControl, TapeSealJob, TapeSealPhase, TapeSealStage, TapeSealStatus,
    UninterruptedTapeSeal,
};

pub(super) use catalog::read_layout;
pub(super) use cursor::SealedCursor;

/// A closed Tape hour is sealed from hour close + this grace. 2026-10-19 (v59 live tape, 23 hours):
/// with +2 m the seal started at :02:00 every hour and the decision loop emitted no cut for 6–17 s
/// (parquet written :02:12–:02:36), so the :01 minute's REST kline (received +8 s, barrier +12 s)
/// arrived late at p90 +12.4 s. +2 m 20 s starts after that minute's kline and barrier and still ends
/// (observed 12–26 s) before the next minute's kline. `# unverified initial` 20 s.
pub const TAPE_SEAL_GRACE: Dur = Dur(140_000_000);
pub const TAPE_ZSTD_LEVEL: i32 = 3;
pub const TAPE_CATALOG_FILE: &str = "_catalog.json";

/// Explicit admission bounds, supplied by the storage owner. The existing `per_hour` names
/// bound one certificate/job (one bounded part, or a legacy whole hour), never an unbounded
/// aggregate hour. `max_catalog_hours` bounds total certificates, including parts. These bound metadata, each job,
/// and each reader batch; they do not shorten the physical prefix or dispose of evidence.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SealedTapeLimits {
    pub max_catalog_bytes: u64,
    pub max_catalog_hours: usize,
    pub max_sources_per_hour: usize,
    pub max_rows_per_hour: u64,
    pub max_source_bytes_per_hour: u64,
    pub max_parquet_bytes_per_hour: u64,
    pub max_record_bytes: usize,
    pub read_batch_rows: usize,
}

impl SealedTapeLimits {
    pub fn validate(&self) -> Result<(), TapeError> {
        if self.max_catalog_bytes == 0
            || self.max_catalog_hours == 0
            || self.max_sources_per_hour == 0
            || self.max_rows_per_hour == 0
            || self.max_source_bytes_per_hour == 0
            || self.max_parquet_bytes_per_hour == 0
            || self.max_record_bytes == 0
            || self.read_batch_rows == 0
        {
            return Err(TapeError::Policy(
                "sealed Tape bounds must be positive".into(),
            ));
        }
        Ok(())
    }
}

/// Only this explicitly supplied store namespace is charged to the original Z2 writer.
/// Other stores sharing the archive root retain their own storage-zone owners.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TapeArchiveOwner {
    pub root: PathBuf,
    pub store: String,
    pub bounds: ArchiveBounds,
}

/// Separate explicit admission for the whole declared local archive tier (row s).
/// This is an in-memory owner value, not a changed certificate/ArchiveOwner wire shape.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TapeArchiveAdmission {
    pub tier_cap_bytes: u64,
    /// Every declared storage-policy row id. Unattributed legacy paths are not this tier.
    pub stores: Vec<String>,
}
impl TapeArchiveAdmission {
    pub(crate) fn validate(&self, owner: &TapeArchiveOwner) -> Result<(), TapeError> {
        let mut seen = std::collections::BTreeSet::new();
        if self.tier_cap_bytes == 0
            || self.stores.is_empty()
            || self.stores.len() > owner.bounds.max_jobs
            || !self.stores.contains(&owner.store)
            || self.stores.iter().any(|s| {
                s.is_empty()
                    || !s
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
                    || !seen.insert(s)
            })
        {
            return Err(TapeError::Policy(
                "invalid explicit archive-tier admission".into(),
            ));
        }
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TapeArchiveReceipt {
    pub first_seq: u64,
    pub last_seq: u64,
    pub job_id: String,
    pub manifest_generation: i64,
    pub copy_path: PathBuf,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ArchiveBinding {
    pub root: PathBuf,
    pub store: String,
    pub manifest_generation: i64,
    pub certificates: Vec<ArchiveReference>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ArchiveReference {
    pub first_seq: u64,
    pub certificate_digest: String,
    pub job_id: String,
    pub job_digest: String,
}

impl TapeArchiveOwner {
    pub(crate) fn validate_fields(&self) -> Result<(), TapeError> {
        self.bounds
            .validate()
            .map_err(|e| TapeError::Policy(e.to_string()))?;
        if !self.root.is_absolute()
            || self.store.is_empty()
            || !self
                .store
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        {
            return Err(TapeError::Policy(
                "invalid explicit Tape archive owner".into(),
            ));
        }
        Ok(())
    }

    pub(crate) fn validated(&self, active: &Path, sealed: &Path) -> Result<Self, TapeError> {
        self.validate_fields()?;
        let root = std::fs::canonicalize(&self.root).map_err(TapeError::io(&self.root))?;
        if !root.is_dir()
            || root.starts_with(active)
            || active.starts_with(&root)
            || root.starts_with(sealed)
            || sealed.starts_with(&root)
        {
            return Err(TapeError::Policy(
                "archive, active and sealed Tape owners must be separate".into(),
            ));
        }
        Ok(Self {
            root,
            store: self.store.clone(),
            bounds: self.bounds.clone(),
        })
    }
}

/// The caller's existing zone cap and StorageBudget policy, not a separate storage budget.
pub struct TapeSealBudget<'a> {
    pub zone: &'a ZoneCap,
    pub preflight: &'a Preflight,
    pub free_space: &'a dyn FreeSpaceProbe,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SealedTapeSource {
    pub segment: u16,
    pub bytes: u64,
    pub sha256: String,
}

/// One bounded certificate, not a copy of the Tape rows. Prefixes use the original physical
/// row encoding, including capture rows and ingest leases, from seq 1 through this hour.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HourSeal {
    pub day: i64,
    pub hour: u8,
    pub sealed_at: Ts,
    pub first_seq: u64,
    pub last_seq: u64,
    pub rows: u64,
    pub sources: Vec<SealedTapeSource>,
    pub logical_hash: String,
    pub parquet_sha256: String,
    pub parquet_bytes: u64,
    pub prefix_before: TapePrefix,
    pub prefix_after: TapePrefix,
}

impl HourSeal {
    pub fn path(&self, sealed_root: &Path) -> Result<PathBuf, TapeError> {
        hour_path(sealed_root, self.id())
    }

    pub(super) fn id(&self) -> SegmentId {
        SegmentId {
            day: self.day,
            hour: self.hour,
            seg: self.sources.last().map_or(0, |s| s.segment),
        }
    }
}

/// A sequential bounded part of one closed hour, using the unchanged physical certificate.
/// Its name is the first original segment index, not an independently allocated namespace.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TapePartSeal {
    pub certificate: HourSeal,
    pub hour_complete: bool,
}

impl TapePartSeal {
    pub fn path(&self, sealed_root: &Path) -> Result<PathBuf, TapeError> {
        let first = self
            .certificate
            .sources
            .first()
            .ok_or_else(|| TapeError::Policy("Tape part has no original source".into()))?;
        part_path(
            sealed_root,
            SegmentId {
                seg: first.segment,
                ..self.certificate.id()
            },
        )
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Catalog {
    format: u32,
    active_root: PathBuf,
    sealed_root: PathBuf,
    hours: Vec<HourSeal>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    parts: Vec<TapePartSeal>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    archive: Option<ArchiveBinding>,
}

pub(crate) struct SealOrigin {
    pub prefix: TapePrefix,
    pub validated_catalog: bool,
    pub through_seq: u64,
    pub archive: Option<TapeArchiveOwner>,
}

pub(super) fn part_path(root: &Path, id: SegmentId) -> Result<PathBuf, TapeError> {
    let mut path = hour_path(root, id)?;
    path.set_file_name(format!("hour={:02}-part={:04}.parquet", id.hour, id.seg));
    Ok(path)
}

pub(super) fn hour_path(root: &Path, id: SegmentId) -> Result<PathBuf, TapeError> {
    let day = id.day_dir()?;
    let date = format!("{}-{}-{}", &day[..4], &day[4..6], &day[6..]);
    Ok(root
        .join(format!("date={date}"))
        .join(format!("hour={:02}.parquet", id.hour)))
}

pub(super) fn hour_ready_at(id: SegmentId) -> Result<Ts, TapeError> {
    id.day
        .checked_mul(24)
        .and_then(|h| h.checked_add(i64::from(id.hour) + 1))
        .and_then(|h| h.checked_mul(Dur::HOUR.0))
        .and_then(|t| t.checked_add(TAPE_SEAL_GRACE.0))
        .map(Ts)
        .ok_or_else(|| TapeError::Policy("Tape hour time overflow".into()))
}

impl SealedCursor {
    /// The unchanged SealedCursor checks schema, canonical physical rows, seq, logical hash and
    /// original before/after prefixes. Only the certified container SHA/bytes change after ZSTD9.
    pub(crate) fn validate_copy(
        path: &Path,
        certificate: &HourSeal,
        job: &TapeSealJob,
        control: &dyn TapeSealControl,
    ) -> Result<(), TapeError> {
        job.token.check(TapeSealStage::VerifyBatch, control)?;
        let mut cursor = Self::open_metered(path, certificate, &job.limits, job.io.clone())?;
        loop {
            job.token.check(TapeSealStage::VerifyBatch, control)?;
            if cursor.read_next()?.is_none() {
                return Ok(());
            }
        }
    }

    pub(crate) fn validate_retained(path: &Path, certificate: &HourSeal) -> Result<(), TapeError> {
        if !path.try_exists().map_err(TapeError::io(path))? {
            return Ok(());
        }
        if std::fs::metadata(path).map_err(TapeError::io(path))?.len() != certificate.parquet_bytes
        {
            return Err(TapeError::corrupt(
                path,
                "retained sealed copy physical bytes changed",
            ));
        }
        let (sha, bytes) = io::hash_file(
            path,
            None,
            io::ReadKind::ParquetSha,
            certificate.parquet_bytes,
        )?;
        if sha != certificate.parquet_sha256 || bytes != certificate.parquet_bytes {
            return Err(TapeError::corrupt(
                path,
                "retained sealed copy differs from original certificate",
            ));
        }
        Ok(())
    }
}
