//! The single Tape writer (ARCHITECTURE.md §3-2 row h "커널 스레드(write-ahead)" · §5-5 "라이브
//! 소비 기록: … 적용 전에 Tape에 기록").
//!
//! Every [`TapeWriter::append`] writes bounded native record batches, flushes and `sync_data`s each segment
//! before returning — the caller applies the inputs only after that (write-ahead). An append that
//! fails leaves the segment as it is (possibly torn) and requires reopen before another append:
//! the continuity scan reconstructs only complete physical rows. The Tape keeps writing at W4 (§3-7 "원장 P0/P1·
//! 보호·Tape만 쓰기"); ENOSPC is [`TapeError::DiskFull`] (W5). A new segment is opened only if the
//! bytes under the Tape root plus one full segment fit the zone cap (row h, Z2).
use std::fs::OpenOptions;
use std::io::BufWriter;
use std::path::{Path, PathBuf};
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
};

use arrow::ipc::writer::StreamWriter;
use crypto_domain::num::Ts;

use super::error::TapeError;
use super::policy::TapePolicy;
use super::reader::TapeReader;
use super::record::{TAPE_SCHEMA, TapeRecord, build_batch, encode_record};
use super::sealed::space::{ActiveFile, Space};
use super::sealed::{
    HourSeal, SealToken, SealedTapeLimits, TapeSealBudget, TapeSealCompletion, TapeSealJob,
    TapeSealPhase, TapeSealStatus, UninterruptedTapeSeal, WriterIdentity,
};
use super::segment::{MAX_SEGMENT_INDEX, SegmentId, TAPE_WRITER_LOCK};
use super::{TapePrefix, physical_row_bytes};
use crate::checkpoint::CheckpointReadControl;
use crate::lake::ZoneCap;
use crate::lake::live_staging::compute_tree_bytes;
use crate::ledger::LedgerError;
use crate::ledger::lock::{LedgerLock, LockOwner, create_ledger_lock};
use crate::retention::durable::sync_parent_dir;

pub(super) mod bounded;
pub(super) mod closed_sources;
#[cfg(test)]
mod failure_tests;
mod hour_candidates;
mod ingest;
use closed_sources::{ClosedSourceProof, ClosedSources};
use hour_candidates::HourCandidates;
use ingest::IngestLeaseState;

/// ARCHITECTURE §3-2 rows h+i and storage_policy rows h+i share Z2. Soak copies (row j,
/// Z3) are a different storage owner and cannot be passed to this hourly composition API.
const HOURLY_TAPE_ZONE: &str = "Z2";

pub struct TapeOptions {
    pub owner: LockOwner,
    pub policy: TapePolicy,
    /// Zone the Tape counts against (storage policy row h `cap.zone`, Z2).
    pub zone: ZoneCap,
    /// Last tape_seq the seal job archived and removed (0 = every segment is present);
    /// [`TapeReader::open_after`].
    pub sealed_through: u64,
}

/// Result of a durable append.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TapeReceipt {
    /// `(first, last)` tape_seq written; `None` for an empty append.
    pub seqs: Option<(u64, u64)>,
    /// Final fragment's segment; `seqs` and `prefix` cover the entire durable append.
    pub segment: Option<SegmentId>,
    /// Every complete physical row through this append, including capture rows.
    pub prefix: TapePrefix,
}

struct OpenSegment {
    id: SegmentId,
    path: PathBuf,
    writer: StreamWriter<BufWriter<ActiveFile>>,
    bytes: u64,
    first_seq: Option<u64>,
    rows: u64,
    prefix_before: TapePrefix,
    prefix_after: TapePrefix,
}

pub struct TapeWriter {
    root: PathBuf,
    policy: TapePolicy,
    zone: ZoneCap,
    next_seq: u64,
    /// Newest segment on disk (open or not): new segments always come after it.
    last_segment: Option<SegmentId>,
    current: Option<OpenSegment>,
    prefix: TapePrefix,
    lineage_uncertain: bool,
    ingest: IngestLeaseState,
    sealed: Option<(PathBuf, SealedTapeLimits)>,
    archive: Option<super::sealed::TapeArchiveOwner>,
    archive_admission: Option<super::sealed::TapeArchiveAdmission>,
    archive_cache: Option<super::sealed::archive::ArchiveCache>,
    last_sealed_hour: Option<SegmentId>,
    last_certified_hour: Option<SegmentId>,
    hour_candidates: HourCandidates,
    closed_sources: ClosedSources,
    space: Arc<Space>,
    identity: Arc<WriterIdentity>,
    seal_token: Option<Arc<SealToken>>,
    writer_lock: Arc<LedgerLock>,
}

impl TapeWriter {
    /// Takes `<root>/.writer.lock`, scans the existing segments (continuity checked) and
    /// continues after the last complete record. No segment is opened until the first append.
    pub fn open(root: &Path, options: TapeOptions) -> Result<TapeWriter, TapeError> {
        Self::open_controlled(root, options, &Default::default())
    }

    pub fn open_controlled(
        root: &Path,
        options: TapeOptions,
        control: &CheckpointReadControl,
    ) -> Result<TapeWriter, TapeError> {
        Self::open_composed(root, options, None, None, None, control)
    }

    /// Reopen the complete physical origin, with certified hourly files and active segments
    /// supplied to the same reader used by recovery. A nonzero legacy `sealed_through` cannot
    /// stand in for the full archived prefix or a durable ingest reservation. Both roots belong
    /// to the same row h+i Z2 cap in `options.zone`; a different zone is explicitly refused.
    pub fn open_with_sealed(
        root: &Path,
        sealed_root: &Path,
        options: TapeOptions,
        limits: SealedTapeLimits,
    ) -> Result<TapeWriter, TapeError> {
        if options.sealed_through != 0 {
            return Err(TapeError::Policy(
                "full sealed Tape composition requires sealed_through = 0".into(),
            ));
        }
        if options.zone.zone != HOURLY_TAPE_ZONE {
            return Err(TapeError::Policy(
                "hourly active/sealed Tape composition requires the shared row h+i Z2 owner".into(),
            ));
        }
        limits.validate()?;
        Self::open_composed(
            root,
            options,
            Some((sealed_root.to_path_buf(), limits)),
            None,
            None,
            &Default::default(),
        )
    }

    /// The same original writer/locked reader and shared Z2 admission, with an explicit local
    /// archive owner. Legacy nonzero sealed_through cannot stand in for original physical rows.
    pub fn open_with_archive(
        root: &Path,
        sealed_root: &Path,
        options: TapeOptions,
        limits: SealedTapeLimits,
        archive: super::sealed::TapeArchiveOwner,
    ) -> Result<TapeWriter, TapeError> {
        Self::open_archive(
            root,
            sealed_root,
            options,
            limits,
            archive,
            None,
            &Default::default(),
        )
    }

    /// Production admission additionally owns the entire declared row-s archive tier cap.
    /// Existing ArchiveOwner literals and persisted certificate/manifest wire remain unchanged.
    pub fn open_with_archive_admission(
        root: &Path,
        sealed_root: &Path,
        options: TapeOptions,
        limits: SealedTapeLimits,
        archive: super::sealed::TapeArchiveOwner,
        admission: super::sealed::TapeArchiveAdmission,
    ) -> Result<TapeWriter, TapeError> {
        Self::open_with_archive_admission_controlled(
            root,
            sealed_root,
            options,
            limits,
            archive,
            admission,
            &Default::default(),
        )
    }

    /// Same physical owner and guards. The startup probe is discarded before returning a writer.
    pub fn open_with_archive_admission_controlled(
        root: &Path,
        sealed_root: &Path,
        options: TapeOptions,
        limits: SealedTapeLimits,
        archive: super::sealed::TapeArchiveOwner,
        admission: super::sealed::TapeArchiveAdmission,
        control: &CheckpointReadControl,
    ) -> Result<TapeWriter, TapeError> {
        control.check().map_err(TapeError::io(root))?;
        admission.validate(&archive)?;
        Self::open_archive(
            root,
            sealed_root,
            options,
            limits,
            archive,
            Some(admission),
            control,
        )
    }

    fn open_archive(
        root: &Path,
        sealed_root: &Path,
        options: TapeOptions,
        limits: SealedTapeLimits,
        archive: super::sealed::TapeArchiveOwner,
        admission: Option<super::sealed::TapeArchiveAdmission>,
        control: &CheckpointReadControl,
    ) -> Result<TapeWriter, TapeError> {
        control.check().map_err(TapeError::io(root))?;
        if options.sealed_through != 0 || options.zone.zone != HOURLY_TAPE_ZONE {
            return Err(TapeError::Policy(
                "archive composition requires the full original shared Z2 owner".into(),
            ));
        }
        options.policy.validate()?;
        limits.validate()?;
        archive.validate_fields()?;
        std::fs::create_dir_all(&archive.root).map_err(TapeError::io(&archive.root))?;
        Self::open_composed(
            root,
            options,
            Some((sealed_root.to_path_buf(), limits)),
            Some(archive),
            admission,
            control,
        )
    }

    fn open_composed(
        root: &Path,
        options: TapeOptions,
        sealed: Option<(PathBuf, SealedTapeLimits)>,
        archive: Option<super::sealed::TapeArchiveOwner>,
        archive_admission: Option<super::sealed::TapeArchiveAdmission>,
        control: &CheckpointReadControl,
    ) -> Result<TapeWriter, TapeError> {
        control.check().map_err(TapeError::io(root))?;
        options.policy.validate()?;
        if let Some((_, limits)) = &sealed {
            limits.validate()?;
            bounded::validate_segment_bound(
                options
                    .policy
                    .max_segment_bytes
                    .min(limits.max_source_bytes_per_hour),
            )?;
        }
        std::fs::create_dir_all(root).map_err(TapeError::io(root))?;
        let lock_stem = root.join(TAPE_WRITER_LOCK.trim_end_matches(".lock"));
        let lock = create_ledger_lock(&lock_stem, &options.owner).map_err(|error| match error {
            LedgerError::WriterBusy { path } => TapeError::WriterBusy { path },
            other => TapeError::Policy(other.to_string()),
        })?;
        let first_seq = options
            .sealed_through
            .checked_add(1)
            .ok_or_else(|| TapeError::Policy("Tape sequence exhausted".into()))?;
        let mut prefix = TapePrefix::new(first_seq)?;
        let mut ingest = IngestLeaseState::new(options.sealed_through == 0);
        let reader = if let Some((sealed_root, limits)) = &sealed {
            std::fs::create_dir_all(sealed_root).map_err(TapeError::io(sealed_root))?;
            if let Some(owner) = &archive {
                TapeReader::open_with_archive(root, sealed_root, limits, owner)?
            } else {
                TapeReader::open_with_sealed(root, sealed_root, limits)?
            }
        } else {
            TapeReader::open_after(root, options.sealed_through)?
        }
        .with_read_control(control);
        let last_sealed_hour = reader.last_sealed_hour();
        let last_certified_hour = reader.last_certified_hour();
        let (scan, proofs) =
            reader.scan_closed_sources(&mut prefix, |row| ingest.observe(&row.record))?;
        let closed_sources = ClosedSources::new(proofs, reader.last_certified_seq());
        let hour_candidates = HourCandidates::from_scan(&scan, last_sealed_hour)?;
        let last_seq = scan
            .iter()
            .filter_map(|s| s.seqs.map(|(_, last)| last))
            .max()
            .unwrap_or(options.sealed_through);
        let active_bytes =
            compute_tree_bytes(root).map_err(|error| TapeError::Policy(error.to_string()))?;
        control.check().map_err(TapeError::io(root))?;
        let sealed_bytes = sealed
            .as_ref()
            .map(|(root, _)| {
                compute_tree_bytes(root).map_err(|error| TapeError::Policy(error.to_string()))
            })
            .transpose()?;
        let archive = archive
            .map(|owner| {
                let (sealed_root, _) = sealed.as_ref().ok_or_else(|| {
                    TapeError::Policy("archive owner needs its original sealed root".into())
                })?;
                let (active, sealed_root) = super::sealed::catalog::owned_roots(root, sealed_root)?;
                owner.validated(&active, &sealed_root)
            })
            .transpose()?;
        let archive_bytes = archive
            .as_ref()
            .map(super::sealed::archive::owned_bytes)
            .transpose()?;
        let space = Arc::new(Space::new(
            options.zone.clone(),
            active_bytes,
            sealed_bytes,
            archive_bytes,
        ));
        let archive_cache = if let Some(owner) = &archive {
            space.bind_archive(archive_bytes)?;
            if let Some(admission) = &archive_admission {
                let bytes = super::sealed::archive::tier_bytes(owner, admission)?;
                space.bind_archive_tier(bytes, admission.tier_cap_bytes)?;
            }
            let (sealed_root, limits) = sealed.as_ref().ok_or_else(|| {
                TapeError::Policy("archive cache needs the original sealed owner".into())
            })?;
            Some(super::sealed::archive::read_cache(
                root,
                sealed_root,
                limits,
            )?)
        } else {
            None
        };
        // Check the original composed cold accounting before exposing any append capability.
        if archive.is_some() {
            space.ensure_segment(0)?;
        }
        control.check().map_err(TapeError::io(root))?;
        Ok(TapeWriter {
            root: root.to_path_buf(),
            policy: options.policy,
            zone: options.zone,
            next_seq: last_seq
                .checked_add(1)
                .ok_or_else(|| TapeError::Policy("Tape sequence exhausted".into()))?,
            last_segment: scan.last().map(|s| s.id),
            current: None,
            prefix,
            lineage_uncertain: false,
            ingest,
            sealed,
            archive,
            archive_admission,
            archive_cache,
            last_sealed_hour,
            last_certified_hour,
            hour_candidates,
            closed_sources,
            space,
            identity: Arc::new(WriterIdentity::new()),
            seal_token: None,
            writer_lock: Arc::new(lock),
        })
    }

    /// `tape_seq` the next record gets.
    pub fn next_seq(&self) -> u64 {
        self.next_seq
    }

    /// Earliest actual unsealed hour, only after every source closed and close + `TAPE_SEAL_GRACE`.
    /// This checks cached native metadata only. A torn original blocks later hours;
    /// an active source, grace wait, or in-flight job has no dispatchable candidate yet.
    pub fn next_closed_unsealed_hour(&self, now: Ts) -> Result<Option<SegmentId>, TapeError> {
        if self.prefix()?.first_seq != 1 {
            return Err(TapeError::Policy(
                "hour candidate requires the complete physical Tape origin".into(),
            ));
        }
        if self.seal_token.is_some() {
            return Ok(None);
        }
        let Some(candidate) = self.hour_candidates.first() else {
            return Ok(None);
        };
        if now < super::sealed::hour_ready_at(candidate.hour)?
            || self
                .current
                .as_ref()
                .is_some_and(|open| open.id.is_same_hour(&candidate.hour))
        {
            return Ok(None);
        }
        if candidate.interrupted_source {
            return Err(TapeError::Policy(
                "earliest unsealed Tape hour has a torn original source".into(),
            ));
        }
        Ok(Some(candidate.hour))
    }

    /// Select the same cached ordered candidate and reserve one original-writer worker job.
    pub fn plan_next_closed_hour_seal(
        &mut self,
        sealed_root: &Path,
        now: Ts,
        limits: &SealedTapeLimits,
        budget: &TapeSealBudget<'_>,
    ) -> Result<Option<TapeSealJob>, TapeError> {
        let Some(hour) = self.next_closed_unsealed_hour(now)? else {
            return Ok(None);
        };
        self.plan_closed_hour_seal(sealed_root, hour, now, limits, budget)
            .map(Some)
    }

    /// One bounded sequential part, selected only from original-writer closed-source proofs.
    /// The same worker/token/accounting implementation serves legacy whole-hour jobs.
    pub fn plan_next_closed_part_seal(
        &mut self,
        sealed_root: &Path,
        now: Ts,
        limits: &SealedTapeLimits,
        budget: &TapeSealBudget<'_>,
    ) -> Result<Option<TapeSealJob>, TapeError> {
        let Some(hour) = self.next_closed_unsealed_hour(now)? else {
            return Ok(None);
        };
        limits.validate()?;
        let (sources, complete) = self.closed_sources.select(hour, limits)?;
        let mut job = self.plan_closed_hour_seal(sealed_root, hour, now, limits, budget)?;
        job.bind_part(sources, complete)?;
        Ok(Some(job))
    }

    pub fn prefix(&self) -> Result<TapePrefix, TapeError> {
        if self.lineage_uncertain {
            return Err(TapeError::Policy(
                "Tape lineage uncertain; reopen required".into(),
            ));
        }
        Ok(self.prefix)
    }

    /// Read this writer's available physical prefix while its exclusive writer lock and an
    /// immutable borrow remain held. An uncertain writer cannot lend a recovery reader.
    pub fn with_locked_reader<T>(
        &self,
        read: impl FnOnce(&TapeReader) -> T,
    ) -> Result<T, TapeError> {
        self.with_locked_reader_controlled(&Default::default(), read)
    }

    /// Lend the same immutable prefix with cancellation while retaining exclusive writer ownership.
    pub fn with_locked_reader_controlled<T>(
        &self,
        control: &CheckpointReadControl,
        read: impl FnOnce(&TapeReader) -> T,
    ) -> Result<T, TapeError> {
        control.check().map_err(TapeError::io(&self.root))?;
        let prefix = self.prefix()?;
        let reader = if let Some((sealed_root, limits)) = &self.sealed {
            if let Some(owner) = &self.archive {
                TapeReader::open_with_archive(&self.root, sealed_root, limits, owner)?
            } else {
                TapeReader::open_with_sealed(&self.root, sealed_root, limits)?
            }
        } else {
            TapeReader::open_after(&self.root, prefix.first_seq - 1)?
        };
        control.check().map_err(TapeError::io(&self.root))?;
        Ok(read(&reader.with_read_control(control)))
    }

    /// Publish-only under this original writer's exclusive ownership. Runtime scheduling is
    /// separate; originals/native prefix stay unchanged. Unpublished copies remain quarantined
    /// and charged to this original cap. No generic maintenance/GC/removal is invoked.
    pub fn publish_verified_archive(
        &mut self,
        first_seq: u64,
        request: &crate::retention::ArchiveRequest,
        budget: &TapeSealBudget<'_>,
        at: Ts,
    ) -> Result<super::sealed::TapeArchiveReceipt, TapeError> {
        let job = self.plan_verified_archive(first_seq, request.clone(), budget, at)?;
        let completion = job.execute(budget, &UninterruptedTapeSeal);
        self.complete_verified_archive(completion)
    }

    /// Cached candidate selection and reservations only: no filesystem/manifest/catalog work.
    /// The caller moves the opaque job into its existing single P3 seal supervisor.
    pub fn plan_next_verified_archive(
        &mut self,
        policy_id: &str,
        budget: &TapeSealBudget<'_>,
        at: Ts,
    ) -> Result<Option<TapeSealJob>, TapeError> {
        if self.seal_token.is_some() {
            return Ok(None);
        }
        let Some(cache) = &self.archive_cache else {
            return Ok(None);
        };
        let Some(first_seq) = cache.pending.first() else {
            return Ok(None);
        };
        let candidate = cache.certificates.get(first_seq).ok_or_else(|| {
            TapeError::Policy("pending archive candidate has no original certificate".into())
        })?;
        let owner = self
            .archive
            .as_ref()
            .ok_or_else(|| TapeError::Policy("archive cache has no original owner".into()))?;
        let date = candidate.certificate.id().day_dir()?;
        let sources = candidate
            .certificate
            .sources
            .iter()
            .map(|source| {
                SegmentId {
                    day: candidate.certificate.day,
                    hour: candidate.certificate.hour,
                    seg: source.segment,
                }
                .path(&cache.active)
            })
            .collect::<Result<Vec<_>, _>>()?;
        let request = crate::retention::ArchiveRequest {
            archive_root: owner.root.clone(),
            store: owner.store.clone(),
            partition: format!("year={}/month={}", &date[..4], &date[4..6]),
            class: crate::retention::RetentionClass::RawRolling,
            source_role: crate::retention::SourceRole::Original,
            policy_id: policy_id.to_owned(),
            schema_version: "crypto.v3.tape.v1".into(),
            sources,
            source_removal_grace_ms: crate::retention::DEFAULT_SOURCE_REMOVAL_GRACE_MS,
            preflight: budget.preflight.clone(),
        };
        self.plan_verified_archive(*first_seq, request, budget, at)
            .map(Some)
    }

    pub fn plan_verified_archive(
        &mut self,
        first_seq: u64,
        request: crate::retention::ArchiveRequest,
        budget: &TapeSealBudget<'_>,
        at: Ts,
    ) -> Result<TapeSealJob, TapeError> {
        let prefix = self.prefix()?;
        if prefix.first_seq != 1
            || self.seal_token.is_some()
            || budget.zone.zone != self.zone.zone
            || self.zone.zone != HOURLY_TAPE_ZONE
            || budget.zone.cap_bytes > self.zone.cap_bytes
        {
            return Err(TapeError::Policy(
                "archive plan requires the idle original shared Z2 owner".into(),
            ));
        }
        let owner = self
            .archive
            .clone()
            .ok_or_else(|| TapeError::Policy("writer has no explicit archive owner".into()))?;
        let cache = self.archive_cache.as_ref().ok_or_else(|| {
            TapeError::Policy("writer has no checked archive candidate cache".into())
        })?;
        let candidate = cache.certificates.get(&first_seq).cloned().ok_or_else(|| {
            TapeError::Policy("archive must select a cached published original certificate".into())
        })?;
        let certificate = &candidate.certificate;
        let paths = certificate
            .sources
            .iter()
            .map(|source| {
                SegmentId {
                    day: certificate.day,
                    hour: certificate.hour,
                    seg: source.segment,
                }
                .path(&cache.active)
            })
            .collect::<Result<Vec<_>, _>>()?;
        crate::retention::validate_archive_request(&request)
            .map_err(|e| TapeError::Policy(e.to_string()))?;
        if request.archive_root != owner.root
            || request.store != owner.store
            || request.class != crate::retention::RetentionClass::RawRolling
            || request.source_role != crate::retention::SourceRole::Original
            || request.sources != paths
            || request.preflight != *budget.preflight
            || at < certificate.sealed_at
            || at < super::sealed::hour_ready_at(certificate.id())?
        {
            return Err(TapeError::Policy(
                "archive request differs from the cached original owner/certificate".into(),
            ));
        }
        let (_, limits) = self
            .sealed
            .as_ref()
            .ok_or_else(|| TapeError::Policy("writer has no original sealed owner".into()))?;
        let tier_peak = owner
            .bounds
            .max_manifest_bytes
            .checked_mul(3)
            .and_then(|n| n.checked_add(owner.bounds.max_copy_bytes))
            .ok_or_else(|| TapeError::Policy("archive peak budget overflow".into()))?;
        let peak = tier_peak
            .checked_add(limits.max_catalog_bytes)
            .ok_or_else(|| TapeError::Policy("archive peak budget overflow".into()))?;
        let token = Arc::new(SealToken {
            owner: Arc::clone(&self.identity),
            hour: certificate.id(),
            phase: std::sync::Mutex::new(TapeSealPhase::Planned),
            canceled: AtomicBool::new(false),
            space: Arc::clone(&self.space),
        });
        let mut job = TapeSealJob {
            active: cache.active.clone(),
            sealed: cache.sealed.clone(),
            now: at,
            limits: limits.clone(),
            origin: super::sealed::SealOrigin {
                prefix,
                validated_catalog: true,
                through_seq: self.next_seq - 1,
                archive: Some(owner.clone()),
            },
            token: Arc::clone(&token),
            writer_lock: Arc::clone(&self.writer_lock),
            zone: budget.zone.clone(),
            preflight: budget.preflight.clone(),
            part: None,
            archive: None,
            io: None,
        };
        job.bind_archive(super::sealed::archive::ArchivePlan {
            owner,
            admission: self.archive_admission.clone(),
            candidate,
            request,
        })?;
        self.space.reserve_archive_job(
            peak,
            tier_peak,
            self.policy.max_segment_bytes,
            budget.zone.cap_bytes,
        )?;
        self.seal_token = Some(token);
        Ok(job)
    }

    /// Accept one authenticated publication without I/O, changing only the candidate cache.
    pub fn complete_verified_archive(
        &mut self,
        completion: TapeSealCompletion,
    ) -> Result<super::sealed::TapeArchiveReceipt, TapeError> {
        if !completion.is_archive {
            return Err(TapeError::Policy(
                "non-archive job requires its native seal completion API".into(),
            ));
        }
        let (certificate, _, receipt) = self.accept_seal_completion(completion)?;
        let receipt = receipt.ok_or_else(|| TapeError::Policy("archive receipt missing".into()))?;
        if receipt.first_seq != certificate.first_seq || receipt.last_seq != certificate.last_seq {
            return Err(TapeError::Policy(
                "archive receipt differs from original native range".into(),
            ));
        }
        let cache = self
            .archive_cache
            .as_mut()
            .ok_or_else(|| TapeError::Policy("archive completion has no original cache".into()))?;
        if cache
            .certificates
            .get(&certificate.first_seq)
            .is_none_or(|c| c.certificate != certificate)
        {
            return Err(TapeError::Policy(
                "archive completion differs from cached certificate".into(),
            ));
        }
        cache.pending.remove(&certificate.first_seq);
        Ok(receipt)
    }

    /// Short writer planning boundary. The opaque job owns all scan/hash/copy/fsync work.
    /// Only one token may be in flight on this original writer instance.
    pub fn plan_closed_hour_seal(
        &mut self,
        sealed_root: &Path,
        hour: SegmentId,
        now: Ts,
        limits: &SealedTapeLimits,
        budget: &TapeSealBudget<'_>,
    ) -> Result<TapeSealJob, TapeError> {
        let prefix = self.prefix()?;
        limits.validate()?;
        if self.seal_token.is_some() {
            return Err(TapeError::Policy(
                "hourly Tape job already in flight".into(),
            ));
        }
        if hour.hour >= 24 || now < super::sealed::hour_ready_at(hour)? {
            return Err(TapeError::Policy(
                "Tape hour has not reached close + TAPE_SEAL_GRACE".into(),
            ));
        }
        let already_sealed = self
            .last_sealed_hour
            .is_some_and(|last| hour <= last || hour.is_same_hour(&last));
        if !already_sealed
            && self
                .hour_candidates
                .first()
                .is_none_or(|first| !first.hour.is_same_hour(&hour))
        {
            return Err(TapeError::Policy(
                "seal must select the earliest actual unsealed Tape hour".into(),
            ));
        }
        if self.zone.zone != HOURLY_TAPE_ZONE
            || budget.zone.zone != self.zone.zone
            || budget.zone.cap_bytes > self.zone.cap_bytes
        {
            return Err(TapeError::Policy(
                "seal budget must use the writer's shared row h+i Z2 cap or a tighter cap".into(),
            ));
        }
        std::fs::create_dir_all(sealed_root).map_err(TapeError::io(sealed_root))?;
        let (active, sealed) = super::sealed::catalog::owned_roots(&self.root, sealed_root)?;
        if prefix.first_seq != 1
            || self
                .current
                .as_ref()
                .is_some_and(|open| open.id.is_same_hour(&hour))
        {
            return Err(TapeError::Policy(
                "seal requires the full origin and only closed segments".into(),
            ));
        }
        if let Some((configured, _)) = &self.sealed {
            let configured =
                std::fs::canonicalize(configured).map_err(TapeError::io(configured))?;
            let requested =
                std::fs::canonicalize(sealed_root).map_err(TapeError::io(sealed_root))?;
            if configured != requested {
                return Err(TapeError::Policy(
                    "writer is bound to another sealed Tape root".into(),
                ));
            }
        }
        let reserved = limits
            .max_parquet_bytes_per_hour
            .checked_add(limits.max_catalog_bytes)
            .ok_or_else(|| TapeError::Policy("seal write budget overflow".into()))?;
        let validated_catalog = self.sealed.is_some();
        self.space.reserve_job(
            reserved,
            self.policy.max_segment_bytes,
            budget.zone.cap_bytes,
        )?;
        let token = Arc::new(SealToken {
            owner: Arc::clone(&self.identity),
            hour,
            phase: std::sync::Mutex::new(TapeSealPhase::Planned),
            canceled: AtomicBool::new(false),
            space: Arc::clone(&self.space),
        });
        self.seal_token = Some(Arc::clone(&token));
        // Bind the owner immediately so future append accounting includes this same Z2 root.
        self.sealed = Some((sealed.clone(), limits.clone()));
        Ok(TapeSealJob {
            active,
            sealed,
            now,
            limits: limits.clone(),
            origin: super::sealed::SealOrigin {
                prefix,
                validated_catalog,
                through_seq: self.next_seq - 1,
                archive: self.archive.clone(),
            },
            token,
            writer_lock: Arc::clone(&self.writer_lock),
            zone: budget.zone.clone(),
            preflight: budget.preflight.clone(),
            part: None,
            archive: None,
            io: None,
        })
    }

    /// Authenticate and accept an already published worker outcome; no filesystem work here.
    pub fn complete_hour_seal(
        &mut self,
        completion: TapeSealCompletion,
    ) -> Result<HourSeal, TapeError> {
        if completion.is_part || completion.is_archive {
            return Err(TapeError::Policy(
                "part job requires complete_part_seal".into(),
            ));
        }
        let certificate = self.accept_seal_completion(completion)?.0;
        self.confirm_sealed_prefix(&certificate, true)?;
        Ok(certificate)
    }

    /// Accept a part while retaining the original hour candidate until its final certificate.
    pub fn complete_part_seal(
        &mut self,
        completion: TapeSealCompletion,
    ) -> Result<super::sealed::TapePartSeal, TapeError> {
        if !completion.is_part || completion.is_archive {
            return Err(TapeError::Policy(
                "whole-hour job requires complete_hour_seal".into(),
            ));
        }
        let (certificate, part, _) = self.accept_seal_completion(completion)?;
        let part =
            part.ok_or_else(|| TapeError::Policy("published part certificate missing".into()))?;
        self.confirm_sealed_prefix(&certificate, part.hour_complete)?;
        Ok(part)
    }

    fn accept_seal_completion(
        &mut self,
        completion: TapeSealCompletion,
    ) -> Result<
        (
            HourSeal,
            Option<super::sealed::TapePartSeal>,
            Option<super::sealed::TapeArchiveReceipt>,
        ),
        TapeError,
    > {
        let token = self
            .seal_token
            .as_ref()
            .ok_or_else(|| TapeError::Policy("no hourly Tape job awaiting completion".into()))?;
        if !Arc::ptr_eq(token, &completion.token)
            || !Arc::ptr_eq(&self.identity, &completion.token.owner)
            || !matches!(
                token.status()?.phase,
                TapeSealPhase::Published | TapeSealPhase::Failed
            )
        {
            return Err(TapeError::Policy(
                "stale or foreign Tape seal completion".into(),
            ));
        }
        token.set_phase(TapeSealPhase::Consumed)?;
        self.seal_token = None;
        Ok((completion.outcome?, completion.part, completion.archive))
    }

    fn confirm_sealed_prefix(
        &mut self,
        certificate: &HourSeal,
        complete: bool,
    ) -> Result<(), TapeError> {
        if let Some(cache) = &mut self.archive_cache {
            let (_, limits) = self
                .sealed
                .as_ref()
                .ok_or_else(|| TapeError::Policy("archive cache has no sealed bounds".into()))?;
            if let Some(existing) = cache.certificates.get(&certificate.first_seq) {
                if existing.certificate != *certificate || existing.complete != complete {
                    return Err(TapeError::Policy(
                        "changed cached native archive certificate".into(),
                    ));
                }
            } else {
                if cache.certificates.len() >= limits.max_catalog_hours {
                    return Err(TapeError::Policy(
                        "archive candidate cache exceeds original certificate bound".into(),
                    ));
                }
                cache.pending.insert(certificate.first_seq);
                cache.certificates.insert(
                    certificate.first_seq,
                    super::sealed::archive::ArchiveCandidate {
                        certificate: certificate.clone(),
                        complete,
                    },
                );
            }
        }
        self.closed_sources.confirm(certificate.last_seq);
        self.last_certified_hour = Some(
            self.last_certified_hour
                .map_or(certificate.id(), |last| last.max(certificate.id())),
        );
        if complete {
            self.hour_candidates.confirm_seal(certificate.id());
            self.last_sealed_hour = Some(
                self.last_sealed_hour
                    .map_or(certificate.id(), |last| last.max(certificate.id())),
            );
        }
        Ok(())
    }

    pub fn hour_seal_status(&self) -> Result<Option<TapeSealStatus>, TapeError> {
        self.seal_token
            .as_ref()
            .map(|token| token.status())
            .transpose()
    }

    /// Cancellation is cooperative. Keep the token/reservation until the worker has stopped.
    pub fn cancel_hour_seal(&self) -> Result<(), TapeError> {
        let token = self
            .seal_token
            .as_ref()
            .ok_or_else(|| TapeError::Policy("no hourly Tape job".into()))?;
        token.canceled.store(true, Ordering::Release);
        Ok(())
    }

    /// A dropped/panicked worker leaves explicit debt. Reap only a terminal failed token.
    pub fn reap_failed_hour_seal(&mut self) -> Result<(), TapeError> {
        let token = self
            .seal_token
            .as_ref()
            .ok_or_else(|| TapeError::Policy("no hourly Tape job".into()))?;
        if token.status()?.phase != TapeSealPhase::Failed {
            return Err(TapeError::Policy(
                "hourly Tape worker has not terminated".into(),
            ));
        }
        token.set_phase(TapeSealPhase::Consumed)?;
        self.seal_token = None;
        Ok(())
    }

    /// Compatibility API delegates to the same plan, worker validation and completion stages.
    pub fn seal_closed_hour(
        &mut self,
        sealed_root: &Path,
        hour: SegmentId,
        now: Ts,
        limits: &SealedTapeLimits,
        budget: &TapeSealBudget<'_>,
    ) -> Result<HourSeal, TapeError> {
        let job = self.plan_closed_hour_seal(sealed_root, hour, now, limits, budget)?;
        self.complete_hour_seal(job.execute(budget, &UninterruptedTapeSeal))
    }

    /// Preserves one append receipt even when its rows require multiple bounded IPC files.
    pub fn append(&mut self, records: &[TapeRecord]) -> Result<TapeReceipt, TapeError> {
        self.prefix()?;
        if records.is_empty() {
            return Ok(TapeReceipt {
                seqs: None,
                segment: self.current.as_ref().map(|s| s.id),
                prefix: self.prefix,
            });
        }
        if records.len() > self.policy.max_records_per_append {
            return Err(TapeError::InvalidRecord {
                reason: format!(
                    "{} records exceed max_records_per_append {}",
                    records.len(),
                    self.policy.max_records_per_append
                ),
            });
        }
        let encoded = records
            .iter()
            .map(|record| encode_record(record, self.policy.max_record_bytes))
            .collect::<Result<Vec<_>, _>>()?;
        let mut ingest = self.ingest;
        for record in records {
            ingest.observe(record)?;
        }
        let batch = build_batch(self.next_seq, &encoded)?;
        let first = self.next_seq;
        let next_seq = first
            .checked_add(records.len() as u64)
            .ok_or_else(|| TapeError::Policy("Tape sequence exhausted".into()))?;
        let newest = encoded
            .iter()
            .map(|r| r.key.available_at)
            .max()
            .map(SegmentId::hour_of)
            .ok_or_else(|| TapeError::Policy("empty append".into()))?;
        let target = self
            .last_segment
            .map_or(newest, |last| if newest < last { last } else { newest });
        self.validate_append_hour(target)?;
        let current_bytes = self
            .current
            .as_ref()
            .filter(|s| s.id.is_same_hour(&target))
            .map(|s| s.bytes);
        let row_bound = self
            .sealed
            .as_ref()
            .map_or(u64::MAX, |(_, limits)| limits.max_rows_per_hour);
        let current_rows = self
            .current
            .as_ref()
            .filter(|s| s.id.is_same_hour(&target))
            .map_or(0, |s| s.rows);
        let fragments = bounded::plan(
            &batch,
            self.segment_bound(),
            current_bytes,
            row_bound,
            current_rows,
        )?;
        self.closed_sources.reserve(fragments.len() + 1)?;
        self.hour_candidates.reserve_hour(target)?;
        let mut candidate = self.prefix;
        let mut written = false;
        let result = (|| {
            let mut last_id = None;
            for fragment in fragments {
                let before = candidate;
                for (relative, record) in records[fragment.offset..fragment.offset + fragment.rows]
                    .iter()
                    .enumerate()
                {
                    candidate.append_canonical(&physical_row_bytes(
                        first + (fragment.offset + relative) as u64,
                        record,
                    )?);
                }
                let segment = self.prepare_segment(target, fragment.rotate, before)?;
                written = true;
                let previous_bytes = segment.bytes;
                write_durable(segment, &batch.slice(fragment.offset, fragment.rows))?;
                if segment.bytes.checked_sub(previous_bytes) != Some(fragment.bytes) {
                    return Err(TapeError::Policy(
                        "native IPC frame size changed after admission".into(),
                    ));
                }
                segment
                    .first_seq
                    .get_or_insert(first + fragment.offset as u64);
                segment.rows += fragment.rows as u64;
                segment.prefix_after = candidate;
                last_id = Some(segment.id);
            }
            last_id.ok_or_else(|| TapeError::Policy("append has no bounded fragments".into()))
        })();
        match result {
            Ok(id) => {
                self.next_seq = next_seq;
                self.prefix = candidate;
                self.ingest = ingest;
                self.hour_candidates.observe_append(id);
                Ok(TapeReceipt {
                    seqs: Some((first, self.next_seq - 1)),
                    segment: Some(id),
                    prefix: self.prefix,
                })
            }
            Err(error) => {
                // The segment may now end in a torn message: never append to it again.
                if written || self.lineage_uncertain {
                    self.current = None;
                    self.lineage_uncertain = true;
                }
                Err(error)
            }
        }
    }

    /// Writes the end-of-stream marker of the open segment and syncs it.
    pub fn close(mut self) -> Result<(), TapeError> {
        if let Some(segment) = self.current.take() {
            close_segment(segment)?;
        }
        Ok(())
    }

    /// The segment this append goes to: the open one, or a new one when the hour of the batch
    /// (never earlier than the newest segment's hour) changed or the open one is full.
    fn validate_append_hour(&self, target: SegmentId) -> Result<(), TapeError> {
        if self
            .last_certified_hour
            .is_some_and(|sealed| target <= sealed || target.is_same_hour(&sealed))
        {
            return Err(TapeError::Policy(
                "append would reopen an already sealed hour".into(),
            ));
        }
        if self
            .seal_token
            .as_ref()
            .is_some_and(|token| target.is_same_hour(&token.hour) || target < token.hour)
        {
            return Err(TapeError::Policy(
                "append would reopen an hour dispatched for seal".into(),
            ));
        }
        Ok(())
    }

    fn prepare_segment(
        &mut self,
        mut target: SegmentId,
        rotate: bool,
        prefix: TapePrefix,
    ) -> Result<&mut OpenSegment, TapeError> {
        let keep = !rotate
            && self
                .current
                .as_ref()
                .is_some_and(|open| open.id.is_same_hour(&target));
        if !keep {
            if let Some(open) = self.current.take() {
                match close_segment(open) {
                    Ok(Some(proof)) => self.closed_sources.push(proof),
                    Ok(None) => {}
                    Err(error) => {
                        self.lineage_uncertain = true;
                        return Err(error);
                    }
                }
            }
            if let Some(last) = self.last_segment.filter(|last| last.is_same_hour(&target)) {
                target.seg = last
                    .seg
                    .checked_add(1)
                    .filter(|seg| *seg <= MAX_SEGMENT_INDEX)
                    .ok_or_else(|| {
                        TapeError::Policy(format!(
                            "more than {} segments in one hour (4-digit segment names)",
                            u32::from(MAX_SEGMENT_INDEX) + 1
                        ))
                    })?;
            }
            let opened = match self.open_segment(target, prefix) {
                Ok(opened) => opened,
                Err(error) => {
                    if !matches!(error, TapeError::ZoneFull { .. }) {
                        self.lineage_uncertain = true;
                    }
                    return Err(error);
                }
            };
            self.last_segment = Some(target);
            self.current = Some(opened);
        }
        self.current
            .as_mut()
            .ok_or_else(|| TapeError::Policy("no open segment".to_string()))
    }

    fn open_segment(&self, id: SegmentId, prefix: TapePrefix) -> Result<OpenSegment, TapeError> {
        self.space.ensure_segment(self.policy.max_segment_bytes)?;
        let path = id.path(&self.root)?;
        if let Some(dir) = path.parent() {
            std::fs::create_dir_all(dir).map_err(TapeError::io(dir))?;
        }
        let file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
            .map_err(TapeError::io(&path))?;
        let mut writer = StreamWriter::try_new_buffered(
            ActiveFile {
                file,
                space: Arc::clone(&self.space),
                hash: sha2::Sha256::default(),
                remaining: self.segment_bound(),
            },
            &TAPE_SCHEMA,
        )
        .map_err(TapeError::arrow(&path))?;
        writer.flush().map_err(TapeError::arrow(&path))?;
        writer
            .get_ref()
            .get_ref()
            .sync_data()
            .map_err(TapeError::io(&path))?;
        sync_parent_dir(&path).map_err(|error| TapeError::Policy(error.to_string()))?;
        let bytes = file_len(&writer, &path)?;
        Ok(OpenSegment {
            id,
            path,
            writer,
            bytes,
            first_seq: None,
            rows: 0,
            prefix_before: prefix,
            prefix_after: prefix,
        })
    }

    fn segment_bound(&self) -> u64 {
        self.sealed
            .as_ref()
            .map_or(self.policy.max_segment_bytes, |(_, limits)| {
                self.policy
                    .max_segment_bytes
                    .min(limits.max_source_bytes_per_hour)
            })
    }
}

impl Drop for TapeWriter {
    fn drop(&mut self) {
        self.identity.alive.store(false, Ordering::Release);
        if let Some(token) = &self.seal_token {
            token.canceled.store(true, Ordering::Release);
        }
    }
}

fn file_len(writer: &StreamWriter<BufWriter<ActiveFile>>, path: &Path) -> Result<u64, TapeError> {
    Ok(writer
        .get_ref()
        .get_ref()
        .metadata()
        .map_err(TapeError::io(path))?
        .len())
}

fn write_durable(
    segment: &mut OpenSegment,
    batch: &arrow::record_batch::RecordBatch,
) -> Result<(), TapeError> {
    let path = segment.path.clone();
    segment
        .writer
        .write(batch)
        .map_err(TapeError::arrow(&path))?;
    segment.writer.flush().map_err(TapeError::arrow(&path))?;
    segment
        .writer
        .get_ref()
        .get_ref()
        .sync_data()
        .map_err(TapeError::io(&path))?;
    segment.bytes = file_len(&segment.writer, &path)?;
    Ok(())
}

fn close_segment(mut segment: OpenSegment) -> Result<Option<ClosedSourceProof>, TapeError> {
    segment
        .writer
        .finish()
        .map_err(TapeError::arrow(&segment.path))?;
    segment
        .writer
        .get_ref()
        .get_ref()
        .sync_data()
        .map_err(TapeError::io(&segment.path))?;
    let Some(first_seq) = segment.first_seq else {
        return Ok(None);
    };
    let file = segment.writer.get_ref().get_ref();
    Ok(Some(ClosedSourceProof {
        id: segment.id,
        bytes: file.metadata().map_err(TapeError::io(&segment.path))?.len(),
        sha256: file.sha256(),
        first_seq,
        last_seq: first_seq + segment.rows - 1,
        rows: segment.rows,
        prefix_before: segment.prefix_before,
        prefix_after: segment.prefix_after,
        terminated: true,
    }))
}

#[cfg(test)]
mod locked_reader_tests {
    use super::*;
    use crypto_domain::num::Ts;

    #[test]
    fn reader_uses_own_rows_holds_lock_and_refuses_uncertain_before_callback()
    -> Result<(), Box<dyn std::error::Error>> {
        let root = tempfile::tempdir()?;
        let options = || TapeOptions {
            owner: LockOwner::current("locked-reader-fixture"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        };
        let mut writer = TapeWriter::open(root.path(), options())?;
        assert_eq!(writer.allocate_ingest_sequence(0, Ts(0))?, 0);
        let rows = writer.with_locked_reader(|reader| {
            assert!(matches!(
                TapeWriter::open(root.path(), options()),
                Err(TapeError::WriterBusy { .. })
            ));
            reader.records().collect::<Result<Vec<_>, _>>()
        })??;
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].tape_seq, 1);
        assert_eq!(
            crate::tape::decode_ingest_lease(&rows[0].record)?
                .ok_or("lease")?
                .first,
            0
        );
        writer
            .current
            .as_mut()
            .ok_or("open segment")?
            .writer
            .finish()?;
        assert!(
            writer
                .allocate_ingest_sequence(TapePolicy::default().ingest_sequence_block_size, Ts(1))
                .is_err()
        );
        let invoked = std::cell::Cell::new(false);
        assert!(writer.with_locked_reader(|_| invoked.set(true)).is_err());
        assert!(
            !invoked.get(),
            "uncertain lineage must refuse before exposing a reader"
        );
        Ok(())
    }
}
