//! A single bounded worker job, without a TapeWriter borrow. No removal or loop.
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufReader, BufWriter, Write};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use arrow::ipc::reader::StreamReader;
use crypto_domain::canonical::encode_hex;
use parquet::arrow::ArrowWriter;
use parquet::basic::{Compression, ZstdLevel};
use parquet::file::properties::WriterProperties;

use super::Catalog;
use super::catalog::{
    catalog_bytes, check_owned, layout_from_catalog, load_catalog, publish_catalog,
    unsealed_segments, validate_files,
};
use super::io::{IoMeter, MeteredRead, ReadKind, hash_file};
use super::{
    HourSeal, SealedCursor, SealedTapeLimits, SealedTapeSource, TAPE_ZSTD_LEVEL, TapeSealBudget,
    TapeSealControl, TapeSealJob, TapeSealPhase, TapeSealStage, hour_path, hour_ready_at,
    space::Space,
};
use crate::lake::live_staging::compute_tree_bytes;
use crate::retention::budget::validate_storage_budget;
use crate::retention::durable::{HashingWriter, sync_parent_dir, temp_path_of};
use crate::retention::rows::LogicalHasher;
use crate::tape::record::encode_record;
use crate::tape::{SegmentEnd, TAPE_SCHEMA, TapeError, TapePrefix, TapeReader, physical_row_bytes};

pub(super) fn seal_hour(
    job: &TapeSealJob,
    budget: &TapeSealBudget<'_>,
    control: &dyn TapeSealControl,
) -> Result<HourSeal, TapeError> {
    let active = &job.active;
    let sealed = &job.sealed;
    let id = job.token.hour;
    let now = job.now;
    let limits = &job.limits;
    let origin = &job.origin;
    limits.validate()?;
    if id.hour >= 24 || now < hour_ready_at(id)? {
        return Err(TapeError::Policy(
            "Tape hour has not reached close + TAPE_SEAL_GRACE".into(),
        ));
    }
    fs::create_dir_all(sealed).map_err(TapeError::io(sealed))?;
    let mut catalog = load_catalog(active, sealed, limits)?;
    let original_catalog = catalog.clone();
    if catalog
        .parts
        .iter()
        .any(|part| part.certificate.id().is_same_hour(&id))
    {
        return Err(TapeError::Policy(
            "legacy whole-hour job cannot replace existing part certificates".into(),
        ));
    }
    validate_files(&catalog, Some(id))?;
    let held =
        compute_tree_bytes(&catalog.sealed_root).map_err(|e| TapeError::Policy(e.to_string()))?;
    job.token.space.bind_sealed(held)?;
    let (previous_seq, previous_prefix) = super::catalog::tail(&catalog)?;
    let existing = catalog
        .hours
        .iter()
        .find(|entry| entry.id().is_same_hour(&id));
    let incremental = origin.validated_catalog && existing.is_none();
    let reader = if incremental {
        TapeReader::from_active_segments(unsealed_segments(&catalog)?, previous_seq)
    } else {
        let (sources, certificates) = if let Some(owner) = &origin.archive {
            let (sources, certificates, _) =
                super::archive::layout_from_catalog(&catalog, limits, owner)?;
            (sources, certificates)
        } else {
            layout_from_catalog(&catalog)?
        };
        TapeReader::from_layout(sources, certificates, limits)
    };
    if let Some(existing) = catalog
        .hours
        .iter()
        .find(|entry| entry.id().is_same_hour(&id))
    {
        let mut prefix = TapePrefix::new(1)?;
        for row in reader.records() {
            let row = row?;
            job.token.check(TapeSealStage::InspectOrigin, control)?;
            prefix.append_canonical(&physical_row_bytes(row.tape_seq, &row.record)?);
            if row.tape_seq == origin.through_seq {
                break;
            }
        }
        if prefix != origin.prefix {
            return Err(TapeError::Policy("Tape changed before seal retry".into()));
        }
        return Ok(existing.clone());
    }
    let hour_segments: Vec<_> = crate::tape::list_segments(&catalog.active_root)?
        .into_iter()
        .filter(|(source, _)| source.is_same_hour(&id))
        .collect();
    if hour_segments.is_empty() || hour_segments.len() > limits.max_sources_per_hour {
        return Err(TapeError::Policy(
            "hour source count exceeds its bound".into(),
        ));
    }
    let source_bytes = hour_segments.iter().try_fold(0_u64, |total, (_, path)| {
        let bytes = fs::metadata(path).map_err(TapeError::io(path))?.len();
        total
            .checked_add(bytes)
            .ok_or_else(|| TapeError::Policy("hour source bytes overflow".into()))
    })?;
    if source_bytes > limits.max_source_bytes_per_hour {
        return Err(TapeError::Policy(
            "hour sources exceed their byte bound".into(),
        ));
    }
    let mut selected_prefix = previous_prefix;
    let (scan, proofs) = TapeReader::from_active_segments(hour_segments, previous_seq)
        .scan_closed_sources(&mut selected_prefix, |_| Ok(()))?;
    let selected: Vec<_> = scan.iter().filter(|s| s.id.is_same_hour(&id)).collect();
    if selected.is_empty()
        || selected.len() > limits.max_sources_per_hour
        || selected
            .iter()
            .any(|s| matches!(s.end, SegmentEnd::TornTail { .. }))
    {
        return Err(TapeError::Policy(
            "hour has no sources, too many sources, or an unclosed/torn segment".into(),
        ));
    }
    let rows = selected
        .iter()
        .try_fold(0_u64, |n, s| n.checked_add(s.records))
        .ok_or_else(|| TapeError::Policy("hour row count overflow".into()))?;
    let first_seq = selected
        .iter()
        .find_map(|s| s.seqs.map(|(first, _)| first))
        .ok_or_else(|| TapeError::Policy("cannot seal an empty hour".into()))?;
    let last_seq = selected
        .iter()
        .rev()
        .find_map(|s| s.seqs.map(|(_, last)| last))
        .ok_or_else(|| TapeError::Policy("cannot seal an empty hour".into()))?;
    if last_seq > origin.through_seq
        || Some(first_seq) != previous_seq.checked_add(1)
        || rows > limits.max_rows_per_hour
        || last_seq
            .checked_sub(first_seq)
            .and_then(|n| n.checked_add(1))
            != Some(rows)
    {
        return Err(TapeError::Policy(
            "hour is not the next complete physical prefix or exceeds its row bound".into(),
        ));
    }
    let paths: Vec<_> = selected.iter().map(|s| s.path.clone()).collect();
    // Reserve the explicit worst case, not an unmeasured compression ratio. Account for both
    // retained originals and sealed copies in the caller's same storage zone.
    let planned = limits
        .max_parquet_bytes_per_hour
        .checked_add(limits.max_catalog_bytes)
        .ok_or_else(|| TapeError::Policy("seal write budget overflow".into()))?;
    validate_storage_budget(
        budget.free_space,
        &catalog.sealed_root,
        budget.preflight,
        planned,
    )
    .map_err(|e| TapeError::Policy(e.to_string()))?;
    let mut prefix = if incremental {
        previous_prefix
    } else {
        TapePrefix::new(1)?
    };
    let mut prefix_before = None;
    let mut prefix_after = None;
    for stored in reader.records() {
        let stored = stored?;
        job.token.check(TapeSealStage::InspectOrigin, control)?;
        if stored.tape_seq == first_seq {
            prefix_before = Some(prefix);
        }
        if (first_seq..=last_seq).contains(&stored.tape_seq) {
            encode_record(&stored.record, limits.max_record_bytes)?;
        }
        prefix.append_canonical(&physical_row_bytes(stored.tape_seq, &stored.record)?);
        if stored.tape_seq == last_seq {
            prefix_after = Some(prefix);
        }
        if stored.tape_seq == origin.through_seq {
            break;
        }
    }
    if prefix != origin.prefix {
        return Err(TapeError::Policy(
            "physical Tape prefix changed before seal".into(),
        ));
    }
    // Reuse the same original-writer source verifier as bounded parts. General lake
    // retention still requires EOS; only a Tape source authenticated under this lease
    // may end at a complete-message EOF after a writer crash.
    let mut logical =
        LogicalHasher::try_new(&TAPE_SCHEMA).map_err(|e| TapeError::Policy(e.to_string()))?;
    for proof in &proofs {
        super::part::inspect_source(
            &proof.id.path(&catalog.active_root)?,
            proof,
            &mut logical,
            job,
            control,
        )?;
    }
    let (logical_rows, logical_hash) = logical.finalize();
    if logical_rows != rows {
        return Err(TapeError::Policy(
            "sealed source schema or row count changed".into(),
        ));
    }
    let originals = selected
        .iter()
        .map(|summary| {
            let bound = fs::metadata(&summary.path)
                .map_err(TapeError::io(&summary.path))?
                .len();
            let (sha256, bytes) =
                hash_file(&summary.path, job.io.clone(), ReadKind::Source, bound)?;
            Ok(SealedTapeSource {
                segment: summary.id.seg,
                bytes,
                sha256,
            })
        })
        .collect::<Result<Vec<_>, TapeError>>()?;
    let certificate = HourSeal {
        day: id.day,
        hour: id.hour,
        sealed_at: now,
        first_seq,
        last_seq,
        rows,
        sources: originals,
        logical_hash,
        parquet_sha256: "0".repeat(64),
        parquet_bytes: limits.max_parquet_bytes_per_hour,
        prefix_before: prefix_before
            .ok_or_else(|| TapeError::Policy("hour first prefix missing".into()))?,
        prefix_after: prefix_after
            .ok_or_else(|| TapeError::Policy("hour final prefix missing".into()))?,
    };
    // Admission before writing: metadata must also fit even at the maximum Parquet size.
    catalog.hours.push(certificate.clone());
    catalog_bytes(&catalog, limits)?;
    let destination = hour_path(&catalog.sealed_root, id)?;
    publish_seal(
        job,
        control,
        original_catalog,
        catalog,
        certificate,
        destination,
        &paths,
    )
}

/// The same conversion, revalidation and atomic publication for legacy hours and bounded parts.
pub(super) fn publish_seal(
    job: &TapeSealJob,
    control: &dyn TapeSealControl,
    original_catalog: Catalog,
    mut catalog: Catalog,
    mut certificate: HourSeal,
    destination: PathBuf,
    paths: &[PathBuf],
) -> Result<HourSeal, TapeError> {
    let limits = &job.limits;
    let active = &job.active;
    let sealed = &job.sealed;
    check_owned(&catalog.sealed_root, &destination)?;
    let temporary = temp_path_of(&destination);
    check_owned(&catalog.sealed_root, &temporary)?;
    if let Some(parent) = destination.parent() {
        fs::create_dir_all(parent).map_err(TapeError::io(parent))?;
    }
    let (sha, bytes) = write_copy(
        &temporary,
        paths,
        &certificate.sources,
        limits,
        job,
        control,
    )?;
    certificate.parquet_sha256 = sha;
    certificate.parquet_bytes = bytes;
    verify_copy(&temporary, &certificate, limits, job, control)?;
    // Recheck every retained original after the conversion. A changing source cannot become
    // an authenticated duplicate, even when its decoded rows happen to be the same.
    for (path, source) in paths.iter().zip(&certificate.sources) {
        job.token.check(TapeSealStage::VerifyBatch, control)?;
        let (sha, bytes) = hash_file(path, job.io.clone(), ReadKind::Source, source.bytes)?;
        if sha != source.sha256 || bytes != source.bytes {
            return Err(TapeError::corrupt(path, "original changed during seal"));
        }
    }
    if load_catalog(active, sealed, limits)? != original_catalog {
        return Err(TapeError::Policy(
            "seal catalog changed since worker inspection".into(),
        ));
    }
    job.token.check(TapeSealStage::Publish, control)?;
    job.token.set_phase(TapeSealPhase::Publishing)?;
    if destination
        .try_exists()
        .map_err(TapeError::io(&destination))?
    {
        // A crash between promotion and catalog publication is retryable only if rebuilding
        // from the same originals produces exactly the completed physical copy.
        verify_copy(&destination, &certificate, limits, job, control)?;
    } else {
        fs::rename(&temporary, &destination).map_err(TapeError::io(&destination))?;
        sync_parent_dir(&destination).map_err(|e| TapeError::Policy(e.to_string()))?;
        verify_copy(&destination, &certificate, limits, job, control)?;
    }
    if job.part.is_some() {
        catalog
            .parts
            .last_mut()
            .ok_or_else(|| TapeError::Policy("missing new part certificate".into()))?
            .certificate = certificate.clone();
    } else {
        *catalog
            .hours
            .last_mut()
            .ok_or_else(|| TapeError::Policy("missing new hour certificate".into()))? =
            certificate.clone();
    }
    let bytes = catalog_bytes(&catalog, limits)?;
    job.token.check(TapeSealStage::Publish, control)?;
    job.token
        .space
        .claim_sealed(bytes.len() as u64)
        .map_err(TapeError::io(
            &catalog.sealed_root.join(super::TAPE_CATALOG_FILE),
        ))?;
    publish_catalog(&catalog, &bytes)?;
    let held =
        compute_tree_bytes(&catalog.sealed_root).map_err(|e| TapeError::Policy(e.to_string()))?;
    job.token.space.bind_sealed(held)?;
    Ok(certificate)
}

fn verify_copy(
    path: &Path,
    certificate: &HourSeal,
    limits: &SealedTapeLimits,
    job: &TapeSealJob,
    control: &dyn TapeSealControl,
) -> Result<(), TapeError> {
    job.token.check(TapeSealStage::VerifyBatch, control)?;
    let mut cursor = SealedCursor::open_metered(path, certificate, limits, job.io.clone())?;
    while cursor.read_next()?.is_some() {
        job.token.check(TapeSealStage::VerifyBatch, control)?;
    }
    Ok(())
}

/// Byte cap is enforced while writing, including the Parquet footer, not after publication.
struct BoundedWriter<W> {
    inner: W,
    remaining: u64,
    space: Arc<Space>,
    meter: Option<Arc<IoMeter>>,
}

impl<W: Write> Write for BoundedWriter<W> {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        if bytes.len() as u64 > self.remaining {
            return Err(io::Error::other("sealed Parquet exceeds its byte bound"));
        }
        self.space.claim_sealed(bytes.len() as u64)?;
        let written = self.inner.write(bytes)?;
        if let Some(meter) = &self.meter {
            meter.record_write(written as u64)?;
        }
        self.remaining -= written as u64;
        Ok(written)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.inner.flush()
    }
}

fn write_copy(
    path: &Path,
    sources: &[PathBuf],
    originals: &[SealedTapeSource],
    limits: &SealedTapeLimits,
    job: &TapeSealJob,
    control: &dyn TapeSealControl,
) -> Result<(String, u64), TapeError> {
    let previous = match fs::metadata(path) {
        Ok(metadata) => metadata.len(),
        Err(error) if error.kind() == io::ErrorKind::NotFound => 0,
        Err(error) => return Err(TapeError::io(path)(error)),
    };
    let file = OpenOptions::new()
        .create(true)
        .truncate(true)
        .write(true)
        .open(path)
        .map_err(TapeError::io(path))?;
    job.token.space.remove_sealed(previous)?;
    let bounded = BoundedWriter {
        inner: HashingWriter::new(file),
        remaining: limits.max_parquet_bytes_per_hour,
        space: Arc::clone(&job.token.space),
        meter: job.io.clone(),
    };
    let properties = WriterProperties::builder()
        .set_compression(Compression::ZSTD(
            ZstdLevel::try_new(TAPE_ZSTD_LEVEL).map_err(|e| TapeError::Policy(e.to_string()))?,
        ))
        .set_max_row_group_row_count(Some(limits.read_batch_rows))
        .set_write_batch_size(limits.read_batch_rows)
        .build();
    let mut writer = ArrowWriter::try_new(
        BufWriter::new(bounded),
        Arc::clone(&TAPE_SCHEMA),
        Some(properties),
    )
    .map_err(|e| TapeError::corrupt(path, e.to_string()))?;
    for (source_path, original) in sources.iter().zip(originals) {
        let file = File::open(source_path).map_err(TapeError::io(source_path))?;
        let reader = StreamReader::try_new(
            BufReader::new(MeteredRead::new(
                file,
                job.io.clone(),
                ReadKind::Source,
                original.bytes,
            )),
            None,
        )
        .map_err(TapeError::arrow(source_path))?;
        if reader.schema().fields() != TAPE_SCHEMA.fields() {
            return Err(TapeError::corrupt(
                source_path,
                "source schema changed during copy",
            ));
        }
        for batch in reader {
            let batch = batch.map_err(TapeError::arrow(source_path))?;
            for offset in (0..batch.num_rows()).step_by(limits.read_batch_rows) {
                job.token.check(TapeSealStage::CopyBatch, control)?;
                let rows = limits.read_batch_rows.min(batch.num_rows() - offset);
                writer
                    .write(&batch.slice(offset, rows))
                    .map_err(|e| TapeError::corrupt(path, e.to_string()))?;
            }
        }
    }
    job.token.check(TapeSealStage::CopyBatch, control)?;
    let buffer = writer
        .into_inner()
        .map_err(|e| TapeError::corrupt(path, e.to_string()))?;
    let bounded = buffer
        .into_inner()
        .map_err(|e| TapeError::io(path)(e.into_error()))?;
    let (file, digest, bytes) = bounded.inner.finish();
    file.sync_all().map_err(TapeError::io(path))?;
    Ok((encode_hex(&digest), bytes))
}
