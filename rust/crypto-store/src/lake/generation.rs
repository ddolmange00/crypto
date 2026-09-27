//! The next manifest generation of an ingest: the written series entry (files, totals, day leaves
//! → `content_root`, sources, jobs), every other series unchanged, series order and the seal.
use crypto_domain::symbol::Venue;

use super::error::LakeError;
use super::ingest::INGEST_WRITER;
use super::manifest::{
    FileEntry, JobEntry, LAKE_MANIFEST_SCHEMA, LakeManifest, LoadedManifest, SealEntry,
    SeriesEntry, SourceEntry,
};
use super::months::{InflightPlan, WriteContext};
use super::rows::LakeRow;
use super::schema::series_order_key;
use super::seal::{SEAL_TAG, compute_content_root, compute_seal_hash};
use super::series::{compute_series_days, compute_series_totals};
use super::staging::compute_staged_digest;

pub(crate) fn build_next_manifest<R: LakeRow>(
    context: &WriteContext<'_>,
    loaded: Option<&LoadedManifest>,
    plan: &InflightPlan,
    now_us: i64,
) -> Result<LakeManifest, LakeError> {
    let staged = context.staged;
    let job = &staged.job;
    let entry = build_series_entry::<R>(context, plan)?;
    let others = match loaded {
        Some(loaded) => loaded
            .manifest
            .series
            .iter()
            .filter(|s| !(s.symbol == job.symbol && s.stream == staged.stream.name()))
            .cloned()
            .collect(),
        None => Vec::new(),
    };
    let series = order_series(others, entry)?;
    Ok(LakeManifest {
        schema: LAKE_MANIFEST_SCHEMA.to_string(),
        venue: job.venue,
        generation: context.generation,
        previous_sha256: loaded.map(|loaded| loaded.sha256.clone()),
        written_at_us: now_us,
        writer: format!("{INGEST_WRITER} {}", env!("CARGO_PKG_VERSION")),
        seal: build_seal(job.venue, &series)?,
        series,
    })
}

/// `series` plus `entry`, in (symbol_rank, stream) order.
pub(crate) fn order_series(
    series: Vec<SeriesEntry>,
    entry: SeriesEntry,
) -> Result<Vec<SeriesEntry>, LakeError> {
    let mut keyed = series
        .into_iter()
        .chain(std::iter::once(entry))
        .map(|s| Ok((series_order_key(s.symbol, s.lake_stream()?), s)))
        .collect::<Result<Vec<_>, LakeError>>()?;
    keyed.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(keyed.into_iter().map(|(_, s)| s).collect())
}

/// Seal entry over the recorded `content_root` of every series.
pub(crate) fn build_seal(venue: Venue, series: &[SeriesEntry]) -> Result<SealEntry, LakeError> {
    let roots = series
        .iter()
        .map(|s| Ok((s.symbol, s.lake_stream()?, s.content_root.clone())))
        .collect::<Result<Vec<_>, LakeError>>()?;
    Ok(SealEntry {
        algorithm: SEAL_TAG.to_string(),
        content_hash: compute_seal_hash(venue, &roots)?,
    })
}

fn build_series_entry<R: LakeRow>(
    context: &WriteContext<'_>,
    plan: &InflightPlan,
) -> Result<SeriesEntry, LakeError> {
    let staged = context.staged;
    let job = &staged.job;
    let previous = context.series;
    let mut files: Vec<FileEntry> = previous.map_or_else(Vec::new, |s| s.files.clone());
    files.extend(plan.parts.iter().map(|part| part.entry.clone()));
    files.sort_by(|a, b| a.path.cmp(&b.path));
    let days = compute_series_days::<R>(
        context.lake_root,
        &staged.schema,
        &files,
        &plan.month_leaves,
    )?;
    let (rows, min_open_time_us, max_open_time_us) = compute_series_totals(&files);
    let (sources, jobs) = build_sources_and_jobs(context, plan)?;
    Ok(SeriesEntry {
        symbol: job.symbol,
        stream: staged.stream.name().to_string(),
        registry_stream: staged.stream.registry_id().to_string(),
        lake_schema: staged.stream.schema_id().to_string(),
        lake_schema_sha256: staged.schema.sha256.clone(),
        empty_interval_semantics: job.empty_interval_semantics,
        // A later job never changes the series lag (historical jobs must match it, a live
        // capture job has none).
        publish_lag_us: previous.map_or(job.publish_lag_us, |s| s.publish_lag_us),
        publish_lag_evidence: previous.map_or_else(
            || job.publish_lag_evidence.clone(),
            |s| s.publish_lag_evidence.clone(),
        ),
        content_root: compute_content_root(
            job.venue,
            job.symbol,
            staged.stream,
            &staged.schema.sha256,
            &days,
        )?,
        day_count: to_i64(days.len() as u64)?,
        files,
        rows,
        min_open_time_us,
        max_open_time_us,
        sources,
        jobs,
    })
}

/// The series' sources plus the job's (each tagged with the job_id), sorted by (uri, job_id), and
/// its jobs plus this job (window, staged_digest) in application order.
fn build_sources_and_jobs(
    context: &WriteContext<'_>,
    plan: &InflightPlan,
) -> Result<(Vec<SourceEntry>, Vec<JobEntry>), LakeError> {
    let job = &context.staged.job;
    let previous = context.series;
    let mut sources: Vec<SourceEntry> = previous.map_or_else(Vec::new, |s| s.sources.clone());
    sources.extend(job.sources.iter().map(|source| SourceEntry {
        uri: source.uri.clone(),
        sha256: source.sha256.clone(),
        bytes: source.bytes,
        source_revision: source.source_revision.clone(),
        retrieved_at_us: source.retrieved_at_us,
        job_id: job.job_id.clone(),
    }));
    sources.sort_by(|a, b| (&a.uri, &a.job_id).cmp(&(&b.uri, &b.job_id)));
    let mut jobs: Vec<JobEntry> = previous.map_or_else(Vec::new, |s| s.jobs.clone());
    jobs.push(JobEntry {
        job_id: job.job_id.clone(),
        generation: context.generation,
        rows_added: to_i64(plan.rows_added)?,
        rows_already_present: to_i64(plan.rows_already_present)?,
        window: job.window,
        staged_digest: compute_staged_digest(&job.files),
    });
    Ok((sources, jobs))
}

pub(crate) fn to_i64(value: u64) -> Result<i64, LakeError> {
    i64::try_from(value).map_err(|_| LakeError::SeriesContract {
        series: "count".to_string(),
        reason: format!("{value} exceeds the i64 range"),
    })
}

pub(crate) fn to_u64(value: i64) -> Result<u64, LakeError> {
    u64::try_from(value).map_err(|_| LakeError::SeriesContract {
        series: "count".to_string(),
        reason: format!("{value} is negative"),
    })
}
