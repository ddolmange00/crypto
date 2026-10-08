//! Explicit archive composition under the original Tape owner. Publication keeps originals.
use arrow::ipc::reader::StreamReader;
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::BufReader;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::{encode_canonical, encode_hex, tagged_hash};
use serde_json::json;

use super::catalog::{self, ComposedLayout, check_owned};
use super::io::{MeteredRead, ReadKind, hash_file};
use super::{
    ArchiveBinding, ArchiveReference, Catalog, HourSeal, SealedCursor, SealedTapeLimits,
    TapeArchiveOwner, TapeArchiveReceipt, TapeSealBudget,
};
use super::{TapeArchiveAdmission, TapeSealControl, TapeSealJob, TapeSealPhase, TapeSealStage};
use crate::lake::staged_rows::EndOfStreamProbe;
use crate::retention::archive::{
    ArchiveControl, ArchiveStage, publish_copy_controlled, validate_archive_copy_controlled,
};
use crate::retention::durable::HashingReader;
use crate::retention::rows::LogicalHasher;
use crate::retention::{
    ArchiveJobEntry, ArchiveManifest, ArchiveRequest, CopyExpectation, RetentionClass, SourceRole,
    compute_job_id, load_manifest_bounded, manifest_path, resolve_archive_path,
};
use crate::tape::record::{decode_batch, encode_record};
use crate::tape::{SegmentId, TAPE_SCHEMA, TapeError, physical_row_bytes};

fn policy(error: impl std::fmt::Display) -> TapeError {
    TapeError::Policy(error.to_string())
}

pub(super) fn certificate_digest(
    certificate: &HourSeal,
    complete: bool,
) -> Result<String, TapeError> {
    let value = json!({"certificate": certificate, "hour_complete": complete});
    let bytes = encode_canonical(&value).map_err(policy)?;
    Ok(encode_hex(&tagged_hash(
        "crypto.v3.tape.archive.certificate.v1",
        &bytes,
    )))
}

/// Bind the immutable published identity, rather than mutable job lifecycle timestamps/state.
/// A later authorized SourceRemoved transition cannot change any original row/copy authority.
fn job_digest(job: &ArchiveJobEntry) -> Result<String, TapeError> {
    let value = json!({
        "job_id":job.job_id,"part_gen":job.part_gen,"partition":job.partition,
        "class":job.class,"source_role":job.source_role,"policy_id":job.policy_id,
        "schema_version":job.schema_version,"sources":job.sources,"input_gen":job.input_gen,
        "row_count":job.row_count,"logical_hash":job.logical_hash,
        "dst_path":job.dst_path,"dst_bytes":job.dst_bytes,"dst_sha256":job.dst_sha256,
    });
    let bytes = encode_canonical(&value).map_err(policy)?;
    Ok(encode_hex(&tagged_hash(
        "crypto.v3.tape.archive.job.v1",
        &bytes,
    )))
}

pub(super) fn validate_binding_metadata(
    catalog: &Catalog,
    limits: &SealedTapeLimits,
) -> Result<(), TapeError> {
    let Some(binding) = &catalog.archive else {
        return Ok(());
    };
    let hex = |s: &str, len: usize| {
        s.len() == len
            && s.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    };
    if binding.certificates.is_empty()
        || binding.certificates.len() > limits.max_catalog_hours
        || !binding.root.is_absolute()
        || binding.store.is_empty()
        || binding.manifest_generation < 1
        || binding
            .certificates
            .windows(2)
            .any(|w| w[0].first_seq >= w[1].first_seq)
        || !binding
            .store
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    {
        return Err(policy("invalid bounded Tape archive binding"));
    }
    let entries = catalog::entries(catalog)?;
    let mut jobs = BTreeSet::new();
    for reference in &binding.certificates {
        let (_, _, certificate, complete) = entries
            .iter()
            .find(|(_, _, c, _)| c.first_seq == reference.first_seq)
            .ok_or_else(|| policy("archive reference has no original certificate"))?;
        // Generic archive IDs are truncated identities, while native certificate/job proofs
        // retain their full digests. Validate each original wire contract independently.
        if !hex(&reference.certificate_digest, 64)
            || !hex(&reference.job_id, crate::retention::archive::JOB_ID_HEX_LEN)
            || !hex(&reference.job_digest, 64)
            || !jobs.insert(&reference.job_id)
            || certificate_digest(certificate, *complete)? != reference.certificate_digest
        {
            return Err(policy("duplicate or changed native archive certificate"));
        }
    }
    Ok(())
}

fn validate_native_bounds(
    owner: &TapeArchiveOwner,
    limits: &SealedTapeLimits,
) -> Result<(), TapeError> {
    if owner.bounds.max_jobs > limits.max_catalog_hours
        || owner.bounds.max_manifest_bytes > limits.max_catalog_bytes
        || owner.bounds.max_sources > limits.max_sources_per_hour
        || owner.bounds.max_source_bytes > limits.max_source_bytes_per_hour
        || owner.bounds.max_rows > limits.max_rows_per_hour
        || owner.bounds.max_copy_bytes > limits.max_parquet_bytes_per_hour
        || owner.bounds.read_batch_rows > limits.read_batch_rows
    {
        return Err(policy(
            "archive bounds cannot enlarge the original native owner limits",
        ));
    }
    Ok(())
}

fn load_owner_manifest(owner: &TapeArchiveOwner) -> Result<ArchiveManifest, TapeError> {
    let path = manifest_path(&owner.root, &owner.store);
    check_owned(&owner.root, &path)?;
    check_owned(&owner.root, &crate::retention::durable::temp_path_of(&path))?;
    load_manifest_bounded(&owner.root, &owner.store, &owner.bounds).map_err(policy)
}

fn bind_job<'a>(
    catalog: &Catalog,
    reference: &ArchiveReference,
    certificate: &HourSeal,
    manifest: &'a ArchiveManifest,
) -> Result<&'a ArchiveJobEntry, TapeError> {
    let job = manifest
        .find_job(&reference.job_id)
        .ok_or_else(|| policy("referenced archive job is missing"))?;
    if !job.state.is_published()
        || job.class != RetentionClass::RawRolling
        || job.source_role != SourceRole::Original
        || compute_job_id(&manifest.store, &job.partition, &job.input_gen).map_err(policy)?
            != job.job_id
        || job_digest(job)? != reference.job_digest
        || u64::try_from(job.row_count).ok() != Some(certificate.rows)
        || job.logical_hash != certificate.logical_hash
        || job.sources.len() != certificate.sources.len()
    {
        return Err(policy(
            "archive job does not authenticate its original Tape certificate",
        ));
    }
    for (actual, expected) in job.sources.iter().zip(&certificate.sources) {
        let id = SegmentId {
            day: certificate.day,
            hour: certificate.hour,
            seg: expected.segment,
        };
        let path = id.path(&catalog.active_root)?;
        if Path::new(&actual.path) != path.as_path()
            || u64::try_from(actual.bytes).ok() != Some(expected.bytes)
            || actual.sha256 != expected.sha256
        {
            return Err(policy("archive source owner or original SHA/bytes differs"));
        }
    }
    Ok(job)
}

fn copy_certificate(certificate: &HourSeal, job: &ArchiveJobEntry) -> Result<HourSeal, TapeError> {
    let mut copy = certificate.clone();
    copy.parquet_sha256 = job
        .dst_sha256
        .clone()
        .ok_or_else(|| policy("archive copy has no SHA"))?;
    copy.parquet_bytes = job
        .dst_bytes
        .and_then(|n| u64::try_from(n).ok())
        .filter(|n| *n > 0)
        .ok_or_else(|| policy("archive copy has no physical byte count"))?;
    Ok(copy)
}

pub(crate) fn read_layout(
    active: &Path,
    sealed: &Path,
    limits: &SealedTapeLimits,
    owner: &TapeArchiveOwner,
) -> Result<ComposedLayout, TapeError> {
    let catalog = catalog::load_catalog(active, sealed, limits)?;
    catalog::validate_files(&catalog, None)?;
    layout_from_catalog(&catalog, limits, owner)
}

pub(super) fn layout_from_catalog(
    catalog: &Catalog,
    limits: &SealedTapeLimits,
    owner: &TapeArchiveOwner,
) -> Result<ComposedLayout, TapeError> {
    let owner = owner.validated(&catalog.active_root, &catalog.sealed_root)?;
    validate_native_bounds(&owner, limits)?;
    let layout = catalog::layout_from_catalog(catalog)?;
    let Some(binding) = &catalog.archive else {
        return Ok((layout.0, layout.1, catalog::last_complete_hour(catalog)?));
    };
    validate_binding_owner(binding, &owner)?;
    let manifest = load_owner_manifest(&owner)?;
    compose_archive(
        catalog,
        limits,
        &owner,
        layout,
        &catalog.sealed_root,
        &owner.root,
        &manifest,
    )
}

/// The receipt authenticates physical files; catalog/manifest retain their original identity.
/// No operation below canonicalizes, probes or reads an immutable origin directory.
pub(crate) fn read_cold_layout(
    active: &Path,
    sealed: &Path,
    limits: &SealedTapeLimits,
    owner: &TapeArchiveOwner,
    replica: &crate::retention::CheckedColdReplica,
) -> Result<ComposedLayout, TapeError> {
    limits.validate()?;
    owner.validate_fields()?;
    validate_native_bounds(owner, limits)?;
    if active.starts_with(sealed)
        || sealed.starts_with(active)
        || owner.root.starts_with(active)
        || active.starts_with(&owner.root)
        || owner.root.starts_with(sealed)
        || sealed.starts_with(&owner.root)
    {
        return Err(policy("cold Tape original owners must remain separate"));
    }
    replica.validate_files().map_err(policy)?;
    let physical_active = replica.read_root(active).map_err(policy)?;
    let physical_sealed = replica.read_root(sealed).map_err(policy)?;
    let path = replica
        .read_file(&sealed.join(super::TAPE_CATALOG_FILE))
        .map_err(policy)?;
    let catalog = catalog::load_catalog_at(active, sealed, &path, limits, true)?;
    catalog::validate_files_in(&catalog, &physical_sealed, None)?;
    let layout = catalog::layout_from_catalog_at(&catalog, &physical_active, &physical_sealed)?;
    let Some(binding) = &catalog.archive else {
        return Ok((layout.0, layout.1, catalog::last_complete_hour(&catalog)?));
    };
    validate_binding_owner(binding, owner)?;
    let physical_archive = replica.read_root(&owner.root).map_err(policy)?;
    let origin_manifest = manifest_path(&owner.root, &owner.store);
    let path = replica.read_file(&origin_manifest).map_err(policy)?;
    let manifest = crate::retention::manifest::load_replica_manifest_bounded(
        &owner.root,
        &path,
        &owner.store,
        &owner.bounds,
    )
    .map_err(policy)?;
    compose_archive(
        &catalog,
        limits,
        owner,
        layout,
        &physical_sealed,
        &physical_archive,
        &manifest,
    )
}

fn compose_archive(
    catalog: &Catalog,
    limits: &SealedTapeLimits,
    owner: &TapeArchiveOwner,
    layout: catalog::TapeLayout,
    sealed_root: &Path,
    archive_root: &Path,
    manifest: &ArchiveManifest,
) -> Result<ComposedLayout, TapeError> {
    let (mut sources, mut certificates) = layout;
    let Some(binding) = &catalog.archive else {
        return Ok((sources, certificates, catalog::last_complete_hour(catalog)?));
    };
    validate_binding_owner(binding, owner)?;
    if manifest.generation < binding.manifest_generation {
        return Err(policy(
            "archive manifest precedes its original Tape publication",
        ));
    }
    let mut destinations = BTreeSet::new();
    let entries: BTreeMap<_, _> = catalog::entries(catalog)?
        .into_iter()
        .map(|entry| (entry.2.first_seq, entry))
        .collect();
    for reference in &binding.certificates {
        let (id, path, certificate, _) = entries
            .get(&reference.first_seq)
            .ok_or_else(|| policy("archive reference has no physical range"))?;
        let id = *id;
        let path = catalog::map_sealed_path(catalog, sealed_root, path)?;
        let job = bind_job(catalog, reference, certificate, manifest)?;
        let destination = resolve_archive_path(archive_root, &job.dst_path);
        check_owned(archive_root, &destination)?;
        if !destinations.insert(destination.clone()) {
            return Err(policy("overlapping archive copy destinations"));
        }
        SealedCursor::validate_retained(&path, certificate)?;
        let copy = copy_certificate(certificate, job)?;
        if copy.parquet_bytes > owner.bounds.max_copy_bytes
            || copy.parquet_bytes > limits.max_parquet_bytes_per_hour
        {
            return Err(policy("archive copy exceeds the native container bound"));
        }
        // Every referenced file is SHA-checked before a native decoder sees it.
        if fs::metadata(&destination)
            .map_err(TapeError::io(&destination))?
            .len()
            != copy.parquet_bytes
        {
            return Err(TapeError::corrupt(
                &destination,
                "archive physical byte count differs",
            ));
        }
        let (sha, bytes) = hash_file(&destination, None, ReadKind::ParquetSha, copy.parquet_bytes)?;
        if bytes != copy.parquet_bytes || sha != copy.parquet_sha256 {
            return Err(TapeError::corrupt(&destination, "archive SHA/bytes differ"));
        }
        let target = sources
            .iter_mut()
            .find(|(source, _)| *source == id)
            .ok_or_else(|| policy("archive source range is missing"))?;
        target.1 = destination.clone();
        certificates.remove(&path);
        if certificates.insert(destination, copy).is_some() {
            return Err(policy("duplicate archive range"));
        }
    }
    Ok((sources, certificates, catalog::last_complete_hour(catalog)?))
}

fn validate_binding_owner(
    binding: &ArchiveBinding,
    owner: &TapeArchiveOwner,
) -> Result<(), TapeError> {
    if binding.root != owner.root || binding.store != owner.store {
        return Err(policy(
            "stored archive binding differs from explicit original owner",
        ));
    }
    Ok(())
}

fn validate_original(
    catalog: &Catalog,
    certificate: &HourSeal,
    sources: &[PathBuf],
    job: &TapeSealJob,
    control: &dyn TapeSealControl,
) -> Result<(), TapeError> {
    let mut prefix = certificate.prefix_before;
    let mut rows = 0_u64;
    let mut logical = LogicalHasher::try_new(&TAPE_SCHEMA).map_err(policy)?;
    for (path, source) in sources.iter().zip(&certificate.sources) {
        job.token.check(TapeSealStage::InspectOrigin, control)?;
        check_owned(&catalog.active_root, path)?;
        if fs::metadata(path).map_err(TapeError::io(path))?.len() != source.bytes {
            return Err(TapeError::corrupt(
                path,
                "original source physical bytes changed",
            ));
        }
        // Authenticate IPC bytes before allowing an IPC decoder to trust any length/shape.
        let (sha, bytes) = hash_file(path, job.io.clone(), ReadKind::Source, source.bytes)?;
        if sha != source.sha256 || bytes != source.bytes {
            return Err(TapeError::corrupt(
                path,
                "original source changed before archive",
            ));
        }
        let input = EndOfStreamProbe::new(HashingReader::new(BufReader::new(MeteredRead::new(
            File::open(path).map_err(TapeError::io(path))?,
            job.io.clone(),
            ReadKind::Source,
            source.bytes,
        ))));
        let mut reader = StreamReader::try_new(input, None).map_err(policy)?;
        if reader.schema().fields() != TAPE_SCHEMA.fields() {
            return Err(policy("archive original schema differs"));
        }
        let mut complete_bytes = reader.get_mut().bytes_read();
        while let Some(batch) = reader.next() {
            job.token.check(TapeSealStage::InspectOrigin, control)?;
            let batch = batch.map_err(policy)?;
            logical.update_batch(&batch).map_err(policy)?;
            for row in decode_batch(&batch).map_err(policy)? {
                if Some(row.tape_seq) != certificate.first_seq.checked_add(rows)
                    || row.tape_seq > certificate.last_seq
                {
                    return Err(policy("archive original physical sequence differs"));
                }
                encode_record(&row.record, job.limits.max_record_bytes)?;
                prefix.append_canonical(&physical_row_bytes(row.tape_seq, &row.record)?);
                rows = rows
                    .checked_add(1)
                    .ok_or_else(|| policy("archive row count overflow"))?;
                if rows > certificate.rows {
                    return Err(policy("archive excess physical rows"));
                }
            }
            complete_bytes = reader.get_mut().bytes_read();
        }
        let input = reader.get_mut();
        let stream_bytes = input.inner.bytes_read();
        let ended_at_eof = input.reached_end_of_file;
        let (digest, bytes) = input.inner.finish().map_err(TapeError::io(path))?;
        if ended_at_eof && stream_bytes != complete_bytes
            || stream_bytes != bytes
            || bytes != source.bytes
            || encode_hex(&digest) != source.sha256
        {
            return Err(TapeError::corrupt(
                path,
                "archive original SHA/bytes/EOS changed",
            ));
        }
    }
    let (logical_rows, hash) = logical.finalize();
    if rows != certificate.rows
        || logical_rows != rows
        || hash != certificate.logical_hash
        || prefix != certificate.prefix_after
    {
        return Err(policy(
            "archive original rows/logical hash/physical prefix differs",
        ));
    }
    Ok(())
}

#[derive(Clone)]
pub(crate) struct ArchiveCandidate {
    pub certificate: HourSeal,
    pub complete: bool,
}

pub(crate) struct ArchiveCache {
    pub active: PathBuf,
    pub sealed: PathBuf,
    pub certificates: BTreeMap<u64, ArchiveCandidate>,
    pub pending: BTreeSet<u64>,
}
/// Built only at cold open. Poll consumes cached bounded metadata, never a manifest/catalog walk.
pub(crate) fn read_cache(
    active: &Path,
    sealed: &Path,
    limits: &SealedTapeLimits,
) -> Result<ArchiveCache, TapeError> {
    let catalog = catalog::load_catalog(active, sealed, limits)?;
    let certificates: BTreeMap<u64, ArchiveCandidate> = catalog::entries(&catalog)?
        .into_iter()
        .map(|(_, _, c, complete)| {
            (
                c.first_seq,
                ArchiveCandidate {
                    certificate: c.clone(),
                    complete,
                },
            )
        })
        .collect();
    let published = catalog
        .archive
        .as_ref()
        .map_or_else(BTreeSet::new, |binding| {
            binding.certificates.iter().map(|r| r.first_seq).collect()
        });
    Ok(ArchiveCache {
        active: catalog.active_root,
        sealed: catalog.sealed_root,
        pending: certificates
            .keys()
            .filter(|first| !published.contains(*first))
            .copied()
            .collect(),
        certificates,
    })
}

pub(crate) struct ArchivePlan {
    pub owner: TapeArchiveOwner,
    pub admission: Option<TapeArchiveAdmission>,
    pub candidate: ArchiveCandidate,
    pub request: ArchiveRequest,
}

struct WorkerControl<'a> {
    job: &'a TapeSealJob,
    runtime: &'a dyn TapeSealControl,
}
impl ArchiveControl for WorkerControl<'_> {
    fn authenticates_closed_source(&self, path: &Path, bytes: u64, sha256: &str) -> bool {
        // The original writer lease, catalog and physical-prefix certificate are checked
        // before generic publication. Rebind every actual read to that exact certificate.
        self.job.archive.as_ref().is_some_and(|plan| {
            let certificate = &plan.candidate.certificate;
            certificate.sources.iter().any(|source| {
                source.bytes == bytes
                    && source.sha256 == sha256
                    && (SegmentId {
                        day: certificate.day,
                        hour: certificate.hour,
                        seg: source.segment,
                    })
                    .path(&self.job.active)
                    .is_ok_and(|expected| expected == path)
            })
        })
    }
    fn checkpoint(&self, stage: ArchiveStage) -> Result<(), crate::retention::RetentionError> {
        let stage = match stage {
            ArchiveStage::InspectOrigin => TapeSealStage::InspectOrigin,
            ArchiveStage::CopyBatch => TapeSealStage::CopyBatch,
            ArchiveStage::VerifyBatch => TapeSealStage::VerifyBatch,
            ArchiveStage::Publish => TapeSealStage::Publish,
        };
        self.job
            .token
            .check(stage, self.runtime)
            .map_err(retention_error)
    }
    fn reserve(&self) -> Result<(), crate::retention::RetentionError> {
        self.checkpoint(ArchiveStage::InspectOrigin)?;
        let plan = self
            .job
            .archive
            .as_ref()
            .ok_or_else(|| retention_error("archive plan missing"))?;
        let owned = owned_bytes(&plan.owner).map_err(retention_error)?;
        let tier = plan
            .admission
            .as_ref()
            .map(|a| tier_bytes(&plan.owner, a))
            .transpose()
            .map_err(retention_error)?;
        self.job
            .token
            .space
            .refresh_archive_reservation(owned, tier)
            .map_err(retention_error)
    }
    fn read(&self, bytes: u64, source: bool) -> std::io::Result<()> {
        if let Some(meter) = &self.job.io {
            meter.record_read(bytes, source)?;
        }
        Ok(())
    }
    fn write(&self, bytes: u64) -> std::io::Result<()> {
        if let Some(meter) = &self.job.io {
            meter.record_write(bytes)?;
        }
        Ok(())
    }
}
fn retention_error(error: impl std::fmt::Display) -> crate::retention::RetentionError {
    crate::retention::RetentionError::InvalidRequest(error.to_string())
}

pub(crate) fn publish(
    job: &TapeSealJob,
    budget: &TapeSealBudget<'_>,
    control: &dyn TapeSealControl,
) -> Result<TapeArchiveReceipt, TapeError> {
    let plan = job
        .archive
        .as_ref()
        .ok_or_else(|| policy("archive plan missing"))?;
    let active = &job.active;
    let sealed = &job.sealed;
    let owner = &plan.owner;
    let limits = &job.limits;
    let first_seq = plan.candidate.certificate.first_seq;
    let request = &plan.request;
    let at = job.now;
    let bridge = WorkerControl {
        job,
        runtime: control,
    };
    let mut catalog = catalog::load_catalog(active, sealed, limits)?;
    let before = catalog.clone();
    let owner = owner.validated(&catalog.active_root, &catalog.sealed_root)?;
    validate_native_bounds(&owner, limits)?;
    catalog::validate_files(&catalog, None)?;
    if let Some(binding) = &catalog.archive
        && (binding.root != owner.root || binding.store != owner.store)
    {
        return Err(policy("archive publication owner differs"));
    }
    let (_, path, certificate, complete) = catalog::entries(&catalog)?
        .into_iter()
        .find(|(_, _, c, _)| c.first_seq == first_seq)
        .ok_or_else(|| policy("archive must select a published original certificate"))?;
    let certificate = certificate.clone();
    if certificate != plan.candidate.certificate || complete != plan.candidate.complete {
        return Err(policy(
            "cached archive candidate differs from original published certificate",
        ));
    }
    if certificate.last_seq > job.origin.through_seq
        || (certificate.last_seq == job.origin.through_seq
            && certificate.prefix_after != job.origin.prefix)
        || job.origin.prefix.first_seq != 1
    {
        return Err(policy(
            "archive candidate exceeds its original full physical prefix",
        ));
    }
    if request.archive_root != owner.root
        || request.store != owner.store
        || request.class != RetentionClass::RawRolling
        || request.source_role != SourceRole::Original
        || request.preflight != *budget.preflight
        || at < certificate.sealed_at
    {
        return Err(policy(
            "archive request differs from original owner/clock/storage policy",
        ));
    }
    let paths = certificate
        .sources
        .iter()
        .map(|s| {
            SegmentId {
                day: certificate.day,
                hour: certificate.hour,
                seg: s.segment,
            }
            .path(&catalog.active_root)
        })
        .collect::<Result<Vec<_>, _>>()?;
    if request.sources != paths {
        return Err(policy(
            "archive request must contain exactly the original certified sources",
        ));
    }
    job.token.check(TapeSealStage::InspectOrigin, control)?;
    if path.try_exists().map_err(TapeError::io(&path))? {
        let (sha, bytes) = hash_file(
            &path,
            job.io.clone(),
            ReadKind::ParquetSha,
            certificate.parquet_bytes,
        )?;
        if sha != certificate.parquet_sha256 || bytes != certificate.parquet_bytes {
            return Err(TapeError::corrupt(
                &path,
                "retained sealed SHA/bytes changed",
            ));
        }
    }
    validate_original(&catalog, &certificate, &paths, job, control)?;
    let published = publish_copy_controlled(
        request,
        &owner.bounds,
        budget.free_space,
        at.0.div_euclid(1_000),
        &bridge,
    )
    .map_err(policy)?;
    let reference = ArchiveReference {
        first_seq,
        certificate_digest: certificate_digest(&certificate, complete)?,
        job_id: published.entry.job_id.clone(),
        job_digest: job_digest(&published.entry)?,
    };
    // Full original authentication is repeated after generic conversion/promotion.
    validate_original(&catalog, &certificate, &paths, job, control)?;
    let copy = copy_certificate(&certificate, &published.entry)?;
    let destination = resolve_archive_path(&owner.root, &published.entry.dst_path);
    check_owned(&owner.root, &destination)?;
    let expected = CopyExpectation {
        row_count: certificate.rows,
        logical_hash: certificate.logical_hash.clone(),
        sha256: copy.parquet_sha256.clone(),
    };
    if !validate_archive_copy_controlled(&destination, &expected, &owner.bounds, Some(&bridge))
        .is_match()
    {
        return Err(policy("archive copy failed bounded verification"));
    }
    SealedCursor::validate_copy(&destination, &copy, job, control)?;
    let binding = catalog.archive.get_or_insert_with(|| ArchiveBinding {
        root: owner.root.clone(),
        store: owner.store.clone(),
        manifest_generation: published.generation,
        certificates: Vec::new(),
    });
    match binding
        .certificates
        .iter()
        .find(|r| r.first_seq == first_seq)
    {
        Some(existing) if existing != &reference => {
            return Err(policy(
                "archive range already has another authenticated publication",
            ));
        }
        Some(_) => {}
        None => {
            binding.certificates.push(reference);
            binding.certificates.sort_by_key(|r| r.first_seq);
        }
    }
    binding.manifest_generation = published.generation;
    if catalog::load_catalog(active, sealed, limits)? != before {
        return Err(policy("Tape catalog changed during archive publication"));
    }
    let bytes = catalog::catalog_bytes(&catalog, limits)?;
    job.token.check(TapeSealStage::Publish, control)?;
    job.token.set_phase(TapeSealPhase::Publishing)?;
    catalog::publish_catalog(&catalog, &bytes)?;
    Ok(TapeArchiveReceipt {
        first_seq,
        last_seq: certificate.last_seq,
        job_id: published.entry.job_id,
        manifest_generation: published.generation,
        copy_path: destination,
    })
}

/// Namespace census under the shared archive root. Other stores/classes are excluded.
/// Path metadata work is itself bounded by the declared manifest byte budget; links fail closed.
pub(crate) fn owned_bytes(owner: &TapeArchiveOwner) -> Result<u64, TapeError> {
    let manifest = load_owner_manifest(owner)?;
    let mut roots = vec![
        owner
            .root
            .join(RetentionClass::RawRolling.as_str())
            .join(&owner.store),
    ];
    for job in &manifest.jobs {
        roots.push(crate::retention::staging_dir(&owner.root, &job.job_id));
    }
    let manifest_path = manifest_path(&owner.root, &owner.store);
    roots.push(crate::retention::durable::temp_path_of(&manifest_path));
    roots.push(manifest_path);
    let mut bytes = 0_u64;
    let mut metadata_bytes = 0_u64;
    for path in &roots {
        charge_census_path(owner, path, &mut metadata_bytes)?;
    }
    while let Some(path) = roots.pop() {
        check_owned(&owner.root, &path)?;
        let metadata = match fs::symlink_metadata(&path) {
            Ok(metadata) => metadata,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(TapeError::io(&path)(e)),
        };
        if metadata.is_dir() {
            for entry in fs::read_dir(&path).map_err(TapeError::io(&path))? {
                let child = entry.map_err(TapeError::io(&path))?.path();
                charge_census_path(owner, &child, &mut metadata_bytes)?;
                roots.push(child);
            }
        } else if metadata.is_file() {
            bytes = bytes
                .checked_add(metadata.len())
                .ok_or_else(|| policy("archive owner byte census overflows"))?;
        } else {
            return Err(TapeError::corrupt(&path, "non-file archive owner entry"));
        }
    }
    Ok(bytes)
}

fn charge_census_path(
    owner: &TapeArchiveOwner,
    path: &Path,
    bytes: &mut u64,
) -> Result<(), TapeError> {
    let relative = path.strip_prefix(&owner.root).map_err(policy)?;
    *bytes = bytes
        .checked_add(relative.as_os_str().len() as u64)
        .ok_or_else(|| policy("archive census metadata overflows"))?;
    if *bytes > owner.bounds.max_manifest_bytes {
        return Err(policy("archive census exceeds owner metadata bound"));
    }
    Ok(())
}

pub(crate) fn tier_bytes(
    owner: &TapeArchiveOwner,
    admission: &TapeArchiveAdmission,
) -> Result<u64, TapeError> {
    admission.validate(owner)?;
    let mut roots = Vec::new();
    for store in &admission.stores {
        for class in RetentionClass::ALL {
            roots.push(owner.root.join(class.as_str()).join(store));
        }
        let manifest = manifest_path(&owner.root, store);
        roots.push(crate::retention::durable::temp_path_of(&manifest));
        roots.push(manifest);
    }
    roots.push(owner.root.join("retention_log.jsonl"));
    roots.push(owner.root.join(".writer.lock"));
    // Staging is not a permanent copy: conservatively count its actual bytes and reserve peak
    // in this tier too. Its original native namespace is also charged once against Z2.
    roots.push(owner.root.join(crate::retention::archive::STAGING_DIR));
    // One existing explicit metadata byte admission for this entire census, including its
    // queued paths. Do not multiply it by stores or infer future chunk counts.
    let metadata_bound = owner.bounds.max_manifest_bytes;
    let mut metadata_bytes = 0_u64;
    let mut bytes = 0_u64;
    let mut seen = BTreeSet::new();
    let mut charge = |path: &Path| -> Result<(), TapeError> {
        let relative = path.strip_prefix(&owner.root).map_err(policy)?;
        metadata_bytes = metadata_bytes
            .checked_add(relative.as_os_str().len() as u64)
            .filter(|n| *n <= metadata_bound)
            .ok_or_else(|| policy("archive-tier census exceeds its metadata bound"))?;
        Ok(())
    };
    for path in &roots {
        charge(path)?;
    }
    while let Some(path) = roots.pop() {
        if !seen.insert(path.clone()) {
            continue;
        }
        check_owned(&owner.root, &path)?;
        let metadata = match fs::symlink_metadata(&path) {
            Ok(m) => m,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(TapeError::io(&path)(e)),
        };
        if metadata.is_dir() {
            for entry in fs::read_dir(&path).map_err(TapeError::io(&path))? {
                let child = entry.map_err(TapeError::io(&path))?.path();
                // Charge before queueing, so even a single wide directory is bounded.
                charge(&child)?;
                roots.push(child);
            }
        } else if metadata.is_file() {
            bytes = bytes
                .checked_add(metadata.len())
                .ok_or_else(|| policy("archive-tier byte census overflow"))?;
        } else {
            return Err(TapeError::corrupt(&path, "non-file archive-tier entry"));
        }
    }
    Ok(bytes)
}

pub(crate) fn finish_accounting(job: &TapeSealJob) -> Result<(), TapeError> {
    let plan = job
        .archive
        .as_ref()
        .ok_or_else(|| policy("archive plan missing"))?;
    let owned = owned_bytes(&plan.owner);
    let sealed = crate::lake::live_staging::compute_tree_bytes(&job.sealed).map_err(policy);
    let tier = plan
        .admission
        .as_ref()
        .map(|a| tier_bytes(&plan.owner, a))
        .transpose();
    // Atomic replacement occurs even on an error, keeping the original writer fail-closed.
    let accounting = job.token.space.finish_archive_job(
        owned.as_ref().ok().copied(),
        sealed.as_ref().ok().copied(),
        tier.as_ref().ok().copied().flatten(),
    );
    owned?;
    sealed?;
    tier?;
    accounting
}
