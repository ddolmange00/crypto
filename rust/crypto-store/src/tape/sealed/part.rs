//! A bounded prefix of original closed files. No whole-history or later active-suffix scan.
use std::fs::{self, File};
use std::io::BufReader;

use arrow::ipc::reader::StreamReader;
use crypto_domain::canonical::encode_hex;

use super::catalog::{catalog_bytes, check_owned, load_catalog, tail, validate_files_at};
use super::io::{MeteredRead, ReadKind, hash_file};
use super::{
    HourSeal, SealedTapeSource, TapePartSeal, TapeSealBudget, TapeSealControl, TapeSealJob,
    TapeSealStage, part_path,
};
use crate::lake::live_staging::compute_tree_bytes;
use crate::lake::staged_rows::EndOfStreamProbe;
use crate::retention::budget::validate_storage_budget;
use crate::retention::durable::HashingReader;
use crate::retention::rows::LogicalHasher;
use crate::tape::record::{decode_batch, encode_record};
use crate::tape::writer::closed_sources::ClosedSourceProof;
use crate::tape::{TAPE_SCHEMA, TapeError, TapePrefix, physical_row_bytes};

pub(super) fn seal_part(
    job: &TapeSealJob,
    budget: &TapeSealBudget<'_>,
    control: &dyn TapeSealControl,
) -> Result<TapePartSeal, TapeError> {
    let (sources, complete) = job
        .part
        .as_ref()
        .ok_or_else(|| TapeError::Policy("part plan missing".into()))?;
    let first = sources
        .first()
        .ok_or_else(|| TapeError::Policy("part has no sources".into()))?;
    let last = sources
        .last()
        .ok_or_else(|| TapeError::Policy("part has no sources".into()))?;
    let mut catalog = load_catalog(&job.active, &job.sealed, &job.limits)?;
    let original_catalog = catalog.clone();
    let destination = part_path(&catalog.sealed_root, first.id)?;
    validate_files_at(&catalog, Some(&destination))?;
    let held =
        compute_tree_bytes(&catalog.sealed_root).map_err(|e| TapeError::Policy(e.to_string()))?;
    job.token.space.bind_sealed(held)?;
    let (previous_seq, previous_prefix) = tail(&catalog)?;
    let source_bytes = sources
        .iter()
        .try_fold(0_u64, |n, p| n.checked_add(p.bytes))
        .ok_or_else(|| TapeError::Policy("part source bytes overflow".into()))?;
    let rows = sources
        .iter()
        .try_fold(0_u64, |n, p| n.checked_add(p.rows))
        .ok_or_else(|| TapeError::Policy("part rows overflow".into()))?;
    if sources.len() > job.limits.max_sources_per_hour
        || source_bytes > job.limits.max_source_bytes_per_hour
        || rows == 0
        || rows > job.limits.max_rows_per_hour
        || first.first_seq
            != previous_seq
                .checked_add(1)
                .ok_or_else(|| TapeError::Policy("Tape seq exhausted".into()))?
        || first.prefix_before != previous_prefix
        || last.last_seq > job.origin.through_seq
        || sources
            .iter()
            .any(|p| !p.id.is_same_hour(&job.token.hour) || p.rows == 0)
        || sources.windows(2).any(|w| {
            w[0].id >= w[1].id
                || w[1].first_seq != w[0].last_seq + 1
                || w[1].prefix_before != w[0].prefix_after
        })
        || (last.last_seq == job.origin.through_seq && last.prefix_after != job.origin.prefix)
    {
        return Err(TapeError::Policy(
            "part does not match its original closed-source prefix or bounds".into(),
        ));
    }
    let planned = job
        .limits
        .max_parquet_bytes_per_hour
        .checked_add(job.limits.max_catalog_bytes)
        .ok_or_else(|| TapeError::Policy("part write budget overflow".into()))?;
    validate_storage_budget(
        budget.free_space,
        &catalog.sealed_root,
        budget.preflight,
        planned,
    )
    .map_err(|e| TapeError::Policy(e.to_string()))?;
    let mut logical =
        LogicalHasher::try_new(&TAPE_SCHEMA).map_err(|e| TapeError::Policy(e.to_string()))?;
    let mut paths = Vec::new();
    let mut originals = Vec::new();
    for source in sources {
        let path = source.id.path(&catalog.active_root)?;
        check_owned(&catalog.active_root, &path)?;
        if fs::metadata(&path).map_err(TapeError::io(&path))?.len() != source.bytes {
            return Err(TapeError::corrupt(&path, "closed original size changed"));
        }
        job.token.check(TapeSealStage::InspectOrigin, control)?;
        // Authenticate the original file before trusting any IPC length/shape in its decoder.
        let (sha, bytes) = hash_file(&path, job.io.clone(), ReadKind::Source, source.bytes)?;
        if sha != source.sha256 || bytes != source.bytes {
            return Err(TapeError::corrupt(
                &path,
                "closed original SHA/bytes changed",
            ));
        }
        inspect_source(&path, source, &mut logical, job, control)?;
        paths.push(path);
        originals.push(SealedTapeSource {
            segment: source.id.seg,
            bytes,
            sha256: sha,
        });
    }
    let (actual_rows, logical_hash) = logical.finalize();
    if actual_rows != rows {
        return Err(TapeError::Policy("part logical row count differs".into()));
    }
    let certificate = HourSeal {
        day: first.id.day,
        hour: first.id.hour,
        sealed_at: job.now,
        first_seq: first.first_seq,
        last_seq: last.last_seq,
        rows,
        sources: originals,
        logical_hash,
        parquet_sha256: "0".repeat(64),
        parquet_bytes: job.limits.max_parquet_bytes_per_hour,
        prefix_before: previous_prefix,
        prefix_after: last.prefix_after,
    };
    catalog.format = 2;
    catalog.parts.push(TapePartSeal {
        certificate: certificate.clone(),
        hour_complete: *complete,
    });
    catalog_bytes(&catalog, &job.limits)?;
    let certificate = super::copy::publish_seal(
        job,
        control,
        original_catalog,
        catalog,
        certificate,
        destination,
        &paths,
    )?;
    Ok(TapePartSeal {
        certificate,
        hour_complete: *complete,
    })
}

pub(super) fn inspect_source(
    path: &std::path::Path,
    source: &ClosedSourceProof,
    logical: &mut LogicalHasher,
    job: &TapeSealJob,
    control: &dyn TapeSealControl,
) -> Result<(), TapeError> {
    let file = File::open(path).map_err(TapeError::io(path))?;
    let input = EndOfStreamProbe::new(HashingReader::new(BufReader::new(MeteredRead::new(
        file,
        job.io.clone(),
        ReadKind::Source,
        source.bytes,
    ))));
    let mut reader = StreamReader::try_new(input, None).map_err(TapeError::arrow(path))?;
    if reader.schema().fields() != TAPE_SCHEMA.fields() {
        return Err(TapeError::corrupt(path, "closed source schema changed"));
    }
    let mut prefix: TapePrefix = source.prefix_before;
    let mut rows = 0_u64;
    let mut complete_bytes = reader.get_mut().bytes_read();
    while let Some(batch) = reader.next() {
        let batch = batch.map_err(TapeError::arrow(path))?;
        for offset in (0..batch.num_rows()).step_by(job.limits.read_batch_rows) {
            job.token.check(TapeSealStage::InspectOrigin, control)?;
            let slice = batch.slice(
                offset,
                job.limits.read_batch_rows.min(batch.num_rows() - offset),
            );
            let decoded = decode_batch(&slice).map_err(|e| TapeError::corrupt(path, e))?;
            for row in decoded {
                if Some(row.tape_seq) != source.first_seq.checked_add(rows)
                    || row.tape_seq > source.last_seq
                {
                    return Err(TapeError::corrupt(
                        path,
                        "closed source physical sequence changed",
                    ));
                }
                encode_record(&row.record, job.limits.max_record_bytes)?;
                prefix.append_canonical(&physical_row_bytes(row.tape_seq, &row.record)?);
                rows += 1;
            }
            logical
                .update_batch(&slice)
                .map_err(|e| TapeError::corrupt(path, e.to_string()))?;
        }
        complete_bytes = reader.get_mut().bytes_read();
    }
    let input = reader.get_mut();
    let stream_bytes = input.inner.bytes_read();
    let ended_at_eof = input.reached_end_of_file;
    let (hash, bytes) = input.inner.finish().map_err(TapeError::io(path))?;
    if ended_at_eof == source.terminated
        || ended_at_eof && stream_bytes != complete_bytes
        || bytes != stream_bytes
        || bytes != source.bytes
        || encode_hex(&hash) != source.sha256
        || rows != source.rows
        || prefix != source.prefix_after
    {
        return Err(TapeError::corrupt(
            path,
            "closed source EOS/rows/SHA/physical prefix changed",
        ));
    }
    Ok(())
}
