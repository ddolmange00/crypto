//! Sealed replay artifacts: completed records and exact expected identity, never a summary grep.
use super::super::kernel_run::{KernelRunSpec, build_kernel_config_for_tape_hash, open_lakes};
use super::super::manifest::{RunWindow, ValidManifest};
use super::lines::RunLine;
use super::{
    KernelStageCommand, KernelStageReport, RunHeaderFacts, RunReport, build_chunks,
    build_run_header, build_run_spec, derive_identity, resolve_grid,
};
use crate::dump::compute_elapsed_ms;
use crypto_store::holdout::HoldoutLedger;
use std::fs::{File, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::time::Instant;

use crypto_domain::canonical::tagged_hash;
use crypto_domain::ids::Digest32;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::lines::{
    CAMPAIGN_SCHEMA, DAY_SCHEMA, FUNNEL_SCHEMA, RUN_SCHEMA, SUMMARY_SCHEMA, SummaryLine,
};
use crate::replay::ReplayError;

const COMPLETED_SCHEMA: &str = "crypto.v3.kernel_replay.completed.v1";
const CONTENT_TAG: &str = "crypto.v3.KernelReplayContent.v1";

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Completion {
    schema: String,
    manifest_hash: String,
    records: u64,
    content_hash: String,
}

pub(super) struct CompletedReplay {
    pub headers: Vec<Value>,
    pub summaries: Vec<SummaryLine>,
    records: u64,
    content_hash: Digest32,
}

fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Manifest {
        rule: "reuse",
        detail: detail.to_string(),
    }
}

fn io(path: &Path, source: std::io::Error) -> ReplayError {
    ReplayError::Io {
        path: path.to_path_buf(),
        source,
    }
}

/// Reads one record at a time; memory scales with run count, not campaigns or calendar days.
fn read_output(
    path: &Path,
    manifest_hash: &str,
    sealed: bool,
) -> Result<CompletedReplay, ReplayError> {
    let file = File::open(path).map_err(|source| io(path, source))?;
    let mut result = CompletedReplay {
        headers: Vec::new(),
        summaries: Vec::new(),
        records: 0,
        content_hash: Digest32([0; 32]),
    };
    let mut reader = BufReader::new(file);
    let mut bytes = Vec::new();
    let mut completion = false;
    let mut phase = 0;
    let mut days = 0;
    let mut campaigns = 0;
    while reader
        .read_until(b'\n', &mut bytes)
        .map_err(|source| io(path, source))?
        != 0
    {
        if completion || bytes.last() != Some(&b'\n') {
            return Err(refuse("trailing records or a torn final record"));
        }
        let record: Value = serde_json::from_slice(&bytes)?;
        let schema = record["schema"]
            .as_str()
            .ok_or_else(|| refuse("record schema"))?;
        if schema == COMPLETED_SCHEMA {
            let seal: Completion = serde_json::from_value(record)?;
            if !sealed
                || phase != 3
                || seal.manifest_hash != manifest_hash
                || seal.records != result.records
                || seal.content_hash != result.content_hash.to_hex()
            {
                return Err(refuse("completion seal, manifest or content mismatch"));
            }
            completion = true;
        } else {
            validate_record(&mut result, record, &mut phase, &mut days, &mut campaigns)?;
            let mut chained = Vec::with_capacity(32 + bytes.len());
            chained.extend_from_slice(&result.content_hash.0);
            chained.extend_from_slice(&bytes);
            result.content_hash = Digest32(tagged_hash(CONTENT_TAG, &chained));
            result.records += 1;
        }
        bytes.clear();
    }
    if phase != 3 || result.headers.len() != result.summaries.len() || completion != sealed {
        return Err(refuse(
            "incomplete output: a sealed summary and funnel are required for every run",
        ));
    }
    Ok(result)
}

fn validate_record(
    result: &mut CompletedReplay,
    record: Value,
    phase: &mut u8,
    days: &mut u64,
    campaigns: &mut u64,
) -> Result<(), ReplayError> {
    let schema = record["schema"]
        .as_str()
        .ok_or_else(|| refuse("record schema"))?;
    if schema == RUN_SCHEMA && (*phase == 0 || *phase == 3) {
        result.headers.push(record);
        (*phase, *days, *campaigns) = (1, 0, 0);
        return Ok(());
    }
    let header = result
        .headers
        .last()
        .ok_or_else(|| refuse("record before run header"))?;
    if record["run_name"] != header["run_name"] || record["symbol"] != header["symbol"] {
        return Err(refuse("record belongs to a different run"));
    }
    match (schema, *phase) {
        (DAY_SCHEMA, 1) => *days += 1,
        (CAMPAIGN_SCHEMA, 1) => *campaigns += 1,
        (SUMMARY_SCHEMA, 1) => {
            let summary: SummaryLine = serde_json::from_value(record)?;
            if header["run_key"].as_str() != Some(summary.run_key.as_str())
                || header["steps"].as_u64() != Some(summary.steps)
                || summary.days != *days
                || summary.campaigns_closed != *campaigns
            {
                return Err(refuse("summary identity or record counts mismatch"));
            }
            result.summaries.push(summary);
            *phase = 2;
        }
        (FUNNEL_SCHEMA, 2) => *phase = 3,
        _ => return Err(refuse("unknown, duplicate or out-of-order replay record")),
    }
    Ok(())
}

/// Seals only an output created by this run after all runs finished successfully.
pub(super) fn seal_completed_output(path: &Path, manifest_hash: &str) -> Result<(), ReplayError> {
    let output = read_output(path, manifest_hash, false)?;
    let seal = Completion {
        schema: COMPLETED_SCHEMA.to_string(),
        manifest_hash: manifest_hash.to_string(),
        records: output.records,
        content_hash: output.content_hash.to_hex(),
    };
    let mut file = OpenOptions::new()
        .append(true)
        .open(path)
        .map_err(|source| io(path, source))?;
    serde_json::to_writer(&mut file, &seal)?;
    file.write_all(b"\n").map_err(|source| io(path, source))?;
    file.sync_all().map_err(|source| io(path, source))
}

pub(super) fn read_completed_output(
    path: &Path,
    manifest_hash: &str,
) -> Result<CompletedReplay, ReplayError> {
    read_output(path, manifest_hash, true)
}

impl CompletedReplay {
    pub fn validate_headers(&self, expected: &[Value]) -> Result<(), ReplayError> {
        if self.headers != expected {
            return Err(refuse(
                "input, kernel, package, policy or capability identity changed; use a new output path",
            ));
        }
        Ok(())
    }
}

pub(super) fn reuse_kernel_stage(
    command: &KernelStageCommand,
    ledger: &HoldoutLedger,
    valid: &ValidManifest,
    observer: &mut dyn FnMut(&RunReport),
    started: Instant,
) -> Result<KernelStageReport, ReplayError> {
    let cached = read_completed_output(&command.out, &valid.manifest_hash.to_hex())?;
    let mut headers = Vec::new();
    for window in &valid.windows {
        let spec = build_run_spec(valid, window, command)?;
        headers.push(serde_json::to_value(derive_run_header(
            &spec, ledger, valid, window, command,
        )?)?);
    }
    cached.validate_headers(&headers)?;
    let runs: Vec<_> = cached
        .summaries
        .into_iter()
        .map(|summary| RunReport {
            summary,
            load_ms: 0,
            elapsed_ms: 0,
        })
        .collect();
    for run in &runs {
        observer(run);
    }
    Ok(KernelStageReport {
        run_id: valid.manifest.run_id.clone(),
        manifest_hash: valid.manifest_hash.to_hex(),
        config_hash: valid.config_hash.to_hex(),
        grid_row: resolve_grid(command.grid)?.map(|grid| grid.row),
        runs,
        elapsed_ms: compute_elapsed_ms(started),
        reused: true,
    })
}

fn derive_run_header(
    spec: &KernelRunSpec,
    ledger: &HoldoutLedger,
    valid: &ValidManifest,
    window: &RunWindow,
    command: &KernelStageCommand,
) -> Result<RunLine, ReplayError> {
    let captured = super::super::kernel_input_identity::build_source_hashes(spec)?;
    let lakes = open_lakes(spec, ledger)?;
    let chunks = build_chunks(spec, command.chunking)?;
    let identity = derive_identity(spec, &lakes, &chunks)?;
    let (config, fingerprint) = build_kernel_config_for_tape_hash(spec, identity.tape_hash)?;
    super::super::kernel_input_identity::validate_source_hashes(&fingerprint, &captured)?;
    build_run_header(
        spec,
        &RunHeaderFacts {
            valid,
            window,
            command,
            config: &config,
            fingerprint: &fingerprint,
            identity: &identity,
            chunks: chunks.len() as u64,
        },
    )
}

#[cfg(test)]
#[path = "reuse_tests.rs"]
mod tests;
