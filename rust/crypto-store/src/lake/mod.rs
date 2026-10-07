//! H1 lake: staging ingest, Parquet partitions, manifest, logical hashes, reader
//! (ARCHITECTURE.md §3-0 · §3-2 rows f·g · §3-8 · §10-5, PLAN I21 · I22 C20-02 · C20-09 · C20-12).
//!
//! Contracts (the only definitions this module implements; their file sha256 is a contract value):
//! `rust/crypto-domain/schemas/lake/{bar_ohlcv,mark_ohlc,agg_trade_flow,open_interest,premium_index,
//! funding_rate,positioning,open_interest_hist,hl_asset_ctx}.v1.json`
//! (row schemas, embedded),
//! `staging_job.v1.json` (Python → Rust handoff), `manifest.v1.json` (venue manifest and hashes).
//!
//! - Streams: only [`LakeStream`] values (bars_1m = R1, mark_1m = R3, trades_1m = R9 rollup,
//!   open_interest_1m = R5, premium_1m = R6, funding_1m = R4 settlements, positioning_1m = R12,
//!   open_interest_hist_1m = R12 OI snapshots, hl_asset_ctx_1m = R13 on venue `hyperliquid`)
//!   have a lake handle; the set is closed at compile
//!   time against `crypto_domain::stream_registry` ([`schema`]).
//! - Live capture staging ([`write_live_staging_job`]): typed rollup rows → a RECEIVED_AT staging
//!   job the same ingest accepts ([`live_staging`]).
//! - Writes (single writer `<lake>/.writer.lock`, DP-1): [`execute_lake_ingest`] (one staging job)
//!   and [`execute_lake_compaction`] (one month partition, library only). Both write part files in
//!   an in-flight directory, rename them into the tree, re-verify them and only then replace the
//!   manifest (temp + rename, `previous_sha256`).
//! - Part files not listed in the manifest ("orphans": left by a crashed write, or replaced by a
//!   compaction) are not lake data: readers open listed files only, `lake verify` reports them,
//!   nothing deletes them (a rerun of the same write may replace one with byte-identical content,
//!   [`publish`]).
//! - Reads: [`LakeReader`] needs a [`LakeReadGuard`] and serves one manifest generation;
//!   [`verify_lake_manifest`] is integrity only (counts and hashes, never rows).
//! - Abandoned staging (row g): [`find_lake_orphan_staging`] lists what is due,
//!   [`execute_lake_staging_cleanup`] removes it under the writer lock ([`staging_gc`]; the
//!   caller is `crypto-runtime maintain --once`).
//! - Hashes ([`seal`]): file sha256 (bytes) vs logical `content_hash`, UTC-day leaves, series
//!   `content_root`, venue `seal.content_hash` — independent of file boundaries and compression.
pub mod arrow_types;
pub mod compact;
pub mod context_rows;
pub mod error;
pub(crate) mod generation;
pub mod hl_rows;
pub mod ingest;
pub mod live_staging;
pub mod manifest;
pub(crate) mod months;
pub(crate) mod part;
pub mod paths;
pub mod publication;
pub(crate) mod publish;
pub mod reader;
pub mod rows;
pub mod sample_rows;
pub mod schema;
pub mod seal;
pub(crate) mod series;
pub mod staged_rows;
pub mod staging;
pub mod staging_gc;
pub mod verify;

pub use arrow_types::{validate_allowed_arrow_type, validate_lake_arrow_schema};
pub use compact::{COMPACT_WRITER, CompactOutcome, CompactRequest, execute_lake_compaction};
pub use context_rows::{FundingRow, OpenInterestHistRow, PositioningRow};
pub use error::{LakeError, RowRule};
pub use hl_rows::HlAssetCtxRow;
pub use ingest::{INGEST_WRITER, IngestOutcome, IngestRequest, ZoneCap, execute_lake_ingest};
pub use live_staging::{
    LIVE_STAGED_FILE, LiveStagingOutcome, LiveStagingRequest, write_live_staging_job,
};
pub use manifest::{
    FileEntry, JobEntry, LAKE_MANIFEST_SCHEMA, LakeManifest, LoadedManifest, SealEntry,
    SeriesEntry, SourceEntry, encode_lake_manifest, load_lake_manifest, load_venue_manifest,
    validate_lake_manifest,
};
pub use part::VerifyFailure;
pub use paths::{
    INFLIGHT_DIR, JOB_FILE, MANIFESTS_DIR, MonthPartition, PartPath, STAGING_DIR,
    lake_manifest_path, resolve_lake_path, staging_job_dir,
};
pub use publication::{
    PublicationBudget, PublicationDisposition, PublicationHistory, PublicationHistorySnapshot,
    PublicationRequest,
};
pub use reader::{LakeRead, LakeReadGuard, LakeReader, select_visible_revisions};
pub use rows::{BarRow, DecodeFailure, LakeRow, MarkRow, mark_source_name};
pub use sample_rows::{OpenInterestRow, PremiumRow, TradeRow};
pub use schema::{
    BAR_COLUMNS, ColumnSpec, EmptyIntervalSemantics, FUNDING_COLUMNS, HL_ASSET_CTX_COLUMNS,
    LAKE_KEY_COLUMNS, LAKE_STORE_ROW, LakeSchema, LakeStream, MARK_COLUMNS, OPEN_INTEREST_COLUMNS,
    OPEN_INTEREST_HIST_COLUMNS, POSITIONING_COLUMNS, PREMIUM_COLUMNS, TRADE_COLUMNS,
    is_lake_registry_stream, load_lake_schema, parse_lake_schema, parse_venue,
    validate_lake_schemas, venue_name,
};
pub use seal::{DayLeaf, SEAL_TAG, SERIES_ROOT_TAG, compute_content_root, compute_seal_hash};
pub use staged_rows::{StagedFileReader, StagedRowCheck};
pub use staging::{
    AvailableAtRule, CAPTURE_URI_PREFIX, LIVE_CAPTURE_EVIDENCE, PUBLIC_ARCHIVE_URL_PREFIX,
    STAGING_JOB_SCHEMA, StagedJob, StagingFile, StagingJob, StagingSource, StagingWindow,
    compute_staged_digest, compute_staging_job_id, load_staging_job, validate_source_uri,
};
pub use staging_gc::{LakeStagingCleanup, execute_lake_staging_cleanup, find_lake_orphan_staging};
pub use verify::{LakeVerifyReport, verify_lake_manifest};
