//! Authenticate completed staging jobs too; lake absence never proves that a row was unpublished.
use super::*;
use crate::lake::paths::{COMPACT_STAGING, DOWNLOAD_STAGING};
use crate::lake::{LakeStream, StagedFileReader, StagedJob, StagedRowCheck, load_staging_job};

impl PublicationHistory {
    pub(super) fn read_staging(
        &mut self,
        guard: &dyn LakeReadGuard,
        budget: &mut ReadBudget,
        lineage: Option<(&str, i64)>,
    ) -> Result<(), LakeError> {
        let directory = self.root.join(super::super::STAGING_DIR);
        budget.check(&directory)?;
        match fs::symlink_metadata(&directory) {
            Ok(metadata) if !metadata.file_type().is_dir() => {
                return Err(refuse(
                    &directory,
                    "staging root is not a regular directory",
                ));
            }
            Ok(_) => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
            Err(e) => return Err(LakeError::io(&directory)(e)),
        }
        let entries = match fs::read_dir(&directory) {
            Ok(entries) => entries,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
            Err(e) => return Err(LakeError::io(&directory)(e)),
        };
        for entry in entries {
            budget.check(&directory)?;
            let entry = entry.map_err(LakeError::io(&directory))?;
            budget.jobs = budget
                .jobs
                .checked_add(1)
                .ok_or_else(|| refuse(&directory, "staging count overflow"))?;
            if budget.jobs > budget.limits.max_jobs {
                return Err(refuse(&directory, "publication staging budget exceeded"));
            }
            // In-flight directories cannot be publication evidence. They are never deleted here.
            let name = entry.file_name();
            if name.to_string_lossy().starts_with(".partial-") {
                continue;
            }
            let path = entry.path();
            if !entry.file_type().map_err(LakeError::io(&path))?.is_dir() {
                return Err(refuse(
                    &path,
                    "publication staging entry is not a regular directory",
                ));
            }
            // These existing lake namespaces hold source downloads and unfinished compaction
            // parts, never completed jobs. Keep their entries in the enumeration budget, but
            // do not turn cache contents into publication evidence or require a job.json.
            if name == DOWNLOAD_STAGING || name == COMPACT_STAGING {
                continue;
            }
            budget.file(&path.join(super::super::JOB_FILE), None)?;
            let staged = load_staging_job(&path)?;
            budget.check(&path)?;
            let job = &staged.job;
            // Still authenticated above (job file, bounded enumeration); its rows are simply not
            // this lineage's publication evidence (`PublicationHistory::load_for_capture`).
            if lineage.is_some_and(|(id, started)| {
                job.created_at_us < started || job.sources.iter().any(|s| s.source_revision != id)
            }) {
                continue;
            }
            // Genuine empty history still checks the bounded native job metadata; no part
            // can contribute an original row to this interval or create absence evidence.
            if self.window.t0_us == self.window.t1_us {
                continue;
            }
            if job.venue
                != if staged.stream == LakeStream::HlAssetCtx1m {
                    Venue::Hyperliquid
                } else {
                    Venue::BinanceUm
                }
                || !CORE_SYMBOLS.contains(&job.symbol)
                || job.window.t0_us >= self.window.t1_us
                || job.window.t1_us <= self.window.t0_us
            {
                continue;
            }
            validate_guard(guard, job.symbol, job.window.t0_us, job.window.t1_us)?;
            match staged.stream {
                LakeStream::Bars1m => {
                    read_job(&staged, &mut self.bars, self.window, self.cutoff, budget)?
                }
                LakeStream::Mark1m => {
                    read_job(&staged, &mut self.marks, self.window, self.cutoff, budget)?
                }
                LakeStream::Trades1m => {
                    read_job(&staged, &mut self.trades, self.window, self.cutoff, budget)?
                }
                LakeStream::OpenInterest1m => read_job(
                    &staged,
                    &mut self.open_interest,
                    self.window,
                    self.cutoff,
                    budget,
                )?,
                LakeStream::Premium1m => {
                    read_job(&staged, &mut self.premium, self.window, self.cutoff, budget)?
                }
                LakeStream::OpenInterestHist1m => {
                    read_job(&staged, &mut self.oi_hist, self.window, self.cutoff, budget)?
                }
                LakeStream::Positioning1m => read_job(
                    &staged,
                    &mut self.positioning,
                    self.window,
                    self.cutoff,
                    budget,
                )?,
                LakeStream::Funding1m => {
                    read_job(&staged, &mut self.funding, self.window, self.cutoff, budget)?
                }
                LakeStream::HlAssetCtx1m => read_job(
                    &staged,
                    &mut self.hl_asset_ctx,
                    self.window,
                    self.cutoff,
                    budget,
                )?,
            }
        }
        Ok(())
    }
}

fn read_job<R: LakeRow>(
    staged: &StagedJob,
    originals: &mut OriginalRows<R>,
    window: StagingWindow,
    cutoff: i64,
    budget: &mut ReadBudget,
) -> Result<(), LakeError> {
    let mut check = StagedRowCheck::new(&staged.job, &staged.schema);
    for file in &staged.job.files {
        let path = staged.file_path(file);
        budget.file(&path, Some(file.bytes))?;
        // IPC batches are producer-defined. Bound the whole declared file before decoding it.
        if usize::try_from(file.rows)
            .ok()
            .is_none_or(|n| n > budget.limits.max_rows)
        {
            return Err(refuse(&path, "publication staging row budget exceeded"));
        }
        let mut reader =
            StagedFileReader::<R>::open_controlled(&path, &staged.schema, &budget.control)?;
        let mut count = 0u64;
        let mut first = None;
        let mut last = None;
        while let Some((offset, rows)) = reader.read_next()? {
            count = count
                .checked_add(rows.len() as u64)
                .ok_or_else(|| refuse(&path, "staging row count overflow"))?;
            if count > file.rows as u64 {
                return Err(refuse(&path, "staging declared row count differs"));
            }
            for (index, row) in rows.into_iter().enumerate() {
                budget.check(&path)?;
                check.validate(&path, offset + index as u64, &row)?;
                first.get_or_insert(row.open_time_us());
                last = Some(row.open_time_us());
                if row.open_time_us() >= window.t0_us
                    && row.open_time_us() < window.t1_us
                    && row.available_at_us() <= cutoff
                {
                    insert_original(originals, staged.job.symbol, row, true, budget, &path)?;
                }
            }
        }
        let (sha256, bytes) = reader.finish()?;
        budget.check(&path)?;
        if sha256 != file.sha256
            || i64::try_from(bytes).ok() != Some(file.bytes)
            || i64::try_from(count).ok() != Some(file.rows)
            || first != Some(file.min_open_time_us)
            || last != Some(file.max_open_time_us)
        {
            return Err(refuse(
                &path,
                "staging publication digest/count/extent differs",
            ));
        }
    }
    Ok(())
}
