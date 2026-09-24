//! Shared fixture of the lake tests: a temporary repository root with `data/lake`, synthetic
//! rows, staging jobs written the way `staging_job.v1.json` specifies, probes and read guards.
use std::collections::BTreeMap;
use std::error::Error;
use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};

use arrow::datatypes::SchemaRef;
use arrow::ipc::CompressionType;
use arrow::ipc::writer::{IpcWriteOptions, StreamWriter};
use arrow::record_batch::RecordBatch;
use crypto_domain::canonical::encode_hex;
use crypto_domain::shadow::MarkSource;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_store::lake::{
    BarRow, IngestOutcome, IngestRequest, LakeError, LakeReadGuard, LakeRow, LakeStream, MarkRow,
    ZoneCap, compute_staging_job_id, execute_lake_ingest, lake_manifest_path, load_lake_schema,
    staging_job_dir, venue_name,
};
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use tempfile::TempDir;

pub type TestResult = Result<(), Box<dyn Error>>;
pub type AnyResult<T> = Result<T, Box<dyn Error>>;

pub const MINUTE: i64 = 60_000_000;
pub const DAY: i64 = 86_400_000_000;
/// 2024-01-31T00:00:00Z.
pub const JAN_31: i64 = 1_706_659_200_000_000;
/// 2024-02-01T00:00:00Z.
pub const FEB_01: i64 = JAN_31 + DAY;
/// Publish lag of the test series (a test value, not a venue measurement).
pub const LAG: i64 = 2_000_000;
pub const NOW: i64 = 1_790_000_000_000_000;
pub const GB: u64 = 1 << 30;

/// A valid bar of `open_time_us` (prices vary with the minute so rows differ).
pub fn bar(open_time_us: i64, revision: i32) -> BarRow {
    let base = 4_200_000_000_000 + (open_time_us / MINUTE) % 1_000 * 1_000_000;
    BarRow {
        open_time_us,
        revision,
        available_at_us: open_time_us + MINUTE + LAG,
        open_e8: base,
        high_e8: base + 50_000_000,
        low_e8: base - 50_000_000,
        close_e8: base + 10_000_000,
        volume_e8: 12_345_678_900,
        quote_volume_e8: Some(5_000_000_000_000_000),
        trade_count: Some(1_234),
        taker_buy_volume_e8: Some(6_000_000_000),
        taker_buy_quote_volume_e8: Some(2_000_000_000_000_000),
    }
}

/// `count` consecutive minute bars from `start`.
pub fn bars(start: i64, count: i64) -> Vec<BarRow> {
    (0..count).map(|i| bar(start + i * MINUTE, 0)).collect()
}

pub fn mark(open_time_us: i64, revision: i32) -> MarkRow {
    let base = 4_210_000_000_000 + (open_time_us / MINUTE) % 1_000 * 1_000_000;
    MarkRow {
        open_time_us,
        revision,
        available_at_us: open_time_us + MINUTE + LAG,
        open_e8: base,
        high_e8: base + 20_000_000,
        low_e8: base - 20_000_000,
        close_e8: base + 5_000_000,
        mark_source: MarkSource::MarkOfficial,
    }
}

pub fn marks(start: i64, count: i64) -> Vec<MarkRow> {
    (0..count).map(|i| mark(start + i * MINUTE, 0)).collect()
}

/// A temporary repository root; the lake root is `<root>/data/lake`.
pub struct Lake {
    _dir: TempDir,
    pub root: PathBuf,
    pub lake: PathBuf,
}

impl Lake {
    pub fn new() -> AnyResult<Self> {
        let dir = TempDir::new()?;
        let root = dir.path().to_path_buf();
        let lake = root.join("data").join("lake");
        fs::create_dir_all(&lake)?;
        Ok(Self {
            _dir: dir,
            root,
            lake,
        })
    }

    pub fn manifest_path(&self) -> PathBuf {
        lake_manifest_path(&self.lake, Venue::BinanceUm)
    }

    /// Ingest with ample free space at [`NOW`].
    pub fn ingest(&self, job_dir: &Path) -> Result<IngestOutcome, LakeError> {
        self.ingest_with(job_dir, &FixedFreeSpace(500 * GB), NOW)
    }

    pub fn ingest_with(
        &self,
        job_dir: &Path,
        probe: &dyn FreeSpaceProbe,
        now_us: i64,
    ) -> Result<IngestOutcome, LakeError> {
        execute_lake_ingest(
            &IngestRequest {
                lake_root: self.lake.clone(),
                job_dir: job_dir.to_path_buf(),
                preflight: test_preflight(),
                zone_cap: test_zone_cap(),
            },
            probe,
            now_us,
        )
    }
}

/// Zone Z1 of the real storage policy (10GB), the lake's zone.
pub fn test_zone_cap() -> ZoneCap {
    ZoneCap {
        zone: "Z1".to_string(),
        cap_bytes: 10 * GB,
    }
}

/// `[preflight]` of the real storage policy (10GB, 1.5×).
pub fn test_preflight() -> Preflight {
    Preflight {
        min_free: ByteSize(10 * GB),
        write_multiplier: DecimalMilli(1500),
    }
}

/// Free-space probe answering a fixed figure.
pub struct FixedFreeSpace(pub u64);

impl FreeSpaceProbe for FixedFreeSpace {
    fn read_available_bytes(&self, _path: &Path) -> io::Result<u64> {
        Ok(self.0)
    }
}

/// Read guard that allows everything.
pub struct AllowAll;

impl LakeReadGuard for AllowAll {
    fn validate_read(&self, _symbol: Symbol, _t0_us: i64, _t1_us: i64) -> Result<(), String> {
        Ok(())
    }
}

/// Read guard that refuses any read of `symbol` overlapping `[t0, t1)`.
pub struct DenyWindow {
    pub symbol: Symbol,
    pub t0: i64,
    pub t1: i64,
}

impl LakeReadGuard for DenyWindow {
    fn validate_read(&self, symbol: Symbol, t0_us: i64, t1_us: i64) -> Result<(), String> {
        if symbol == self.symbol && t0_us < self.t1 && self.t0 < t1_us {
            Err(format!("window [{}, {}) is locked", self.t0, self.t1))
        } else {
            Ok(())
        }
    }
}

/// A staging job to write: sources are named, their sha256 is the sha256 of the name.
#[derive(Debug, Clone)]
pub struct Job {
    pub venue: Venue,
    pub symbol: Symbol,
    pub stream: LakeStream,
    pub sources: Vec<String>,
    pub publish_lag_us: i64,
    pub unit: &'static str,
    pub window: Option<(i64, i64)>,
}

pub fn sha256_hex(bytes: &[u8]) -> String {
    encode_hex(&Sha256::digest(bytes))
}

impl Job {
    pub fn bars(symbol: Symbol, source: &str) -> Job {
        Job {
            venue: Venue::BinanceUm,
            symbol,
            stream: LakeStream::Bars1m,
            sources: vec![source.to_string()],
            publish_lag_us: LAG,
            unit: "MILLIS",
            window: None,
        }
    }

    pub fn marks(symbol: Symbol, source: &str) -> Job {
        Job {
            stream: LakeStream::Mark1m,
            ..Job::bars(symbol, source)
        }
    }

    pub fn source_sha256(&self) -> Vec<String> {
        self.sources
            .iter()
            .map(|s| sha256_hex(s.as_bytes()))
            .collect()
    }

    pub fn id(&self) -> String {
        let sha = self.source_sha256();
        let refs: Vec<&str> = sha.iter().map(String::as_str).collect();
        compute_staging_job_id(self.venue, self.symbol, self.stream, &refs)
    }

    /// Writes one Arrow IPC stream file per element of `files` (lake schema) and `job.json`.
    pub fn stage<R: LakeRow>(&self, lake: &Path, files: &[Vec<R>]) -> AnyResult<PathBuf> {
        let schema = load_lake_schema(self.stream)?;
        let batches = files
            .iter()
            .map(|rows| Ok(vec![R::build_batch(rows, &schema.arrow_schema)?]))
            .collect::<AnyResult<Vec<_>>>()?;
        let ranges = files
            .iter()
            .map(|rows| {
                let min = rows
                    .iter()
                    .map(LakeRow::open_time_us)
                    .min()
                    .ok_or("empty file")?;
                let max = rows
                    .iter()
                    .map(LakeRow::open_time_us)
                    .max()
                    .ok_or("empty file")?;
                Ok((rows.len() as i64, min, max))
            })
            .collect::<AnyResult<Vec<_>>>()?;
        self.stage_batches(lake, &schema.arrow_schema, &batches, &ranges, false)
    }

    /// Writes `batches[i]` as file i with `schema` (ZSTD bodies when `zstd`) and `job.json`
    /// recording `ranges[i]` = (rows, min open_time, max open_time).
    pub fn stage_batches(
        &self,
        lake: &Path,
        schema: &SchemaRef,
        batches: &[Vec<RecordBatch>],
        ranges: &[(i64, i64, i64)],
        zstd: bool,
    ) -> AnyResult<PathBuf> {
        let dir = staging_job_dir(lake, &self.id());
        fs::create_dir_all(&dir)?;
        let mut records = Vec::new();
        for (index, (file_batches, (rows, min, max))) in batches.iter().zip(ranges).enumerate() {
            let name = format!("part-{index:06}.arrows");
            write_ipc(&dir.join(&name), schema, file_batches, zstd)?;
            let bytes = fs::read(dir.join(&name))?;
            records.push(json!({
                "path": name, "rows": rows, "bytes": bytes.len(), "sha256": sha256_hex(&bytes),
                "min_open_time_us": min, "max_open_time_us": max,
            }));
        }
        let first = ranges.iter().map(|r| r.1).min().ok_or("no files")?;
        let last = ranges.iter().map(|r| r.2).max().ok_or("no files")?;
        let window = self.window.unwrap_or((
            first.div_euclid(DAY) * DAY,
            last.div_euclid(DAY) * DAY + DAY,
        ));
        let document = self.job_json(&load_lake_schema(self.stream)?.sha256, records, window);
        fs::write(dir.join("job.json"), serde_json::to_vec_pretty(&document)?)?;
        Ok(dir)
    }

    fn job_json(&self, lake_schema_sha256: &str, files: Vec<Value>, window: (i64, i64)) -> Value {
        let sources: Vec<Value> = self
            .sources
            .iter()
            .zip(self.source_sha256())
            .map(|(name, sha)| {
                json!({
                    "uri": format!("https://data.binance.vision/data/futures/um/monthly/klines/{name}.zip"),
                    "sha256": sha, "bytes": 1000, "source_revision": format!("CHECKSUM {sha}"),
                    "retrieved_at_us": NOW,
                })
            })
            .collect();
        let empty = if self.venue == Venue::BinanceUm {
            "GAP"
        } else {
            "NO_TRADE"
        };
        json!({
            "schema": "crypto.v3.lake.staging_job.v1",
            "job_id": self.id(),
            "created_at_us": NOW,
            "producer": "crypto-store lake tests",
            "venue": venue_name(self.venue),
            "symbol": self.symbol.code(),
            "stream": self.stream.name(),
            "lake_schema": self.stream.schema_id(),
            "lake_schema_sha256": lake_schema_sha256,
            "source_time_unit": self.unit,
            "label_semantics": "START",
            "empty_interval_semantics": empty,
            "publish_lag_us": self.publish_lag_us,
            "publish_lag_evidence": "tests: fixed lag",
            "window": {"t0_us": window.0, "t1_us": window.1},
            "sources": sources,
            "files": files,
        })
    }
}

pub fn write_ipc(
    path: &Path,
    schema: &SchemaRef,
    batches: &[RecordBatch],
    zstd: bool,
) -> TestResult {
    let options = if zstd {
        IpcWriteOptions::default().try_with_compression(Some(CompressionType::ZSTD))?
    } else {
        IpcWriteOptions::default()
    };
    let mut writer = StreamWriter::try_new_with_options(File::create(path)?, schema, options)?;
    for batch in batches {
        writer.write(batch)?;
    }
    writer.finish()?;
    Ok(())
}

/// Rewrites `job.json` of `dir` through `edit`.
pub fn edit_job_json(dir: &Path, edit: impl FnOnce(&mut Value)) -> TestResult {
    let path = dir.join("job.json");
    let mut document: Value = serde_json::from_slice(&fs::read(&path)?)?;
    edit(&mut document);
    fs::write(path, serde_json::to_vec_pretty(&document)?)?;
    Ok(())
}

/// Records the current sha256 and bytes of staged file `index` in `job.json`.
pub fn refresh_file_record(dir: &Path, index: usize) -> TestResult {
    let path = dir.join(format!("part-{index:06}.arrows"));
    let bytes = fs::read(path)?;
    edit_job_json(dir, |document| {
        document["files"][index]["sha256"] = json!(sha256_hex(&bytes));
        document["files"][index]["bytes"] = json!(bytes.len());
    })
}

/// Every file under `root` (relative `/` path → bytes); directories are recorded as `<dir>`.
pub fn snapshot(root: &Path) -> AnyResult<BTreeMap<String, Vec<u8>>> {
    let mut out = BTreeMap::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        for entry in fs::read_dir(&dir)? {
            let path = entry?.path();
            let key = path
                .strip_prefix(root)?
                .components()
                .map(|c| c.as_os_str().to_string_lossy().into_owned())
                .collect::<Vec<_>>()
                .join("/");
            if path.is_dir() {
                out.insert(key, b"<dir>".to_vec());
                stack.push(path);
            } else {
                out.insert(key, fs::read(&path)?);
            }
        }
    }
    Ok(out)
}

/// Copies directory `from` to `to` (files only, recursively).
pub fn copy_dir(from: &Path, to: &Path) -> TestResult {
    fs::create_dir_all(to)?;
    for entry in fs::read_dir(from)? {
        let entry = entry?;
        let target = to.join(entry.file_name());
        if entry.file_type()?.is_dir() {
            copy_dir(&entry.path(), &target)?;
        } else {
            fs::copy(entry.path(), target)?;
        }
    }
    Ok(())
}

/// Part files of the lake tree (`binance_um/…`), relative `/` paths, sorted; none before the first
/// published part created the venue directory.
pub fn part_files(lake: &Path) -> AnyResult<Vec<String>> {
    let venue = lake.join("binance_um");
    if !venue.try_exists()? {
        return Ok(Vec::new());
    }
    Ok(snapshot(&venue)?
        .into_iter()
        .filter(|(key, bytes)| key.ends_with(".parquet") && bytes != b"<dir>")
        .map(|(key, _)| format!("binance_um/{key}"))
        .collect())
}
