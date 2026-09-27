//! Error type of the lake module. Every variant names the file, column, row or series it is about.
//! Row-rule and key errors name venue/symbol/stream (through the staged file path), open_time,
//! column and rule only — never a row's values (a FINAL-window row must not leak into logs).
use std::fmt;
use std::io;
use std::path::{Path, PathBuf};

use crypto_domain::canonical::CanonicalError;
use crypto_domain::symbol::Symbol;

use crate::retention::RetentionError;

/// Row rule of a lake schema (`row_rules`) that a staged or lake row broke.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RowRule {
    RevisionNonNegative,
    RevisionZero,
    MinuteAligned,
    SourceTimeUnit,
    InsideWindow,
    AvailableAfterClose,
    PublishLag,
    KeyOrder,
    PriceOrder,
    VolumeNonNegative,
    QuoteVolumeNonNegative,
    TakerBuyVolumeNonNegative,
    TakerBuyQuoteVolumeNonNegative,
    TakerBuyWithinVolume,
    TakerBuyQuoteWithinQuoteVolume,
    TradeCountNonNegative,
    DecimalPrecision,
    MarkSourceName,
    TradeVolumeNonNegative,
    CvdIsDelta,
    AggTradeIdSpan,
    SampleInsideMinute,
    OpenInterestNonNegative,
    PremiumPricePositive,
    BasisIsDelta,
    SampleSourceName,
    AvailableBeforeStaging,
    FundingTimeInsideMinute,
    FundingIntervalHours,
    SnapshotOnFiveMinutes,
    RatioPositive,
    MaxLeverageRange,
}

impl RowRule {
    pub const fn text(self) -> &'static str {
        match self {
            Self::RevisionNonNegative => "revision >= 0",
            Self::RevisionZero => {
                "historical staging jobs carry revision 0 only (a correction is never staged)"
            }
            Self::MinuteAligned => "open_time is a whole UTC minute (open_time % interval_us == 0)",
            Self::SourceTimeUnit => {
                "open_time is a plausible instant in the declared source_time_unit (parse_epoch window)"
            }
            Self::InsideWindow => "open_time lies inside the job window [t0_us, t1_us)",
            Self::AvailableAfterClose => "available_at >= open_time + interval_us",
            Self::PublishLag => "available_at = open_time + interval_us + publish_lag_us",
            Self::KeyOrder => {
                "(open_time, revision) unique and rows sorted by sort_key across the whole job"
            }
            Self::PriceOrder => {
                "0 < low_e8 <= min(open_e8, close_e8) and max(open_e8, close_e8) <= high_e8"
            }
            Self::VolumeNonNegative => "volume_e8 >= 0",
            Self::QuoteVolumeNonNegative => "quote_volume_e8 >= 0 when present",
            Self::TakerBuyVolumeNonNegative => "taker_buy_volume_e8 >= 0 when present",
            Self::TakerBuyQuoteVolumeNonNegative => "taker_buy_quote_volume_e8 >= 0 when present",
            Self::TakerBuyWithinVolume => "taker_buy_volume_e8 <= volume_e8",
            Self::TakerBuyQuoteWithinQuoteVolume => {
                "taker_buy_quote_volume_e8 <= quote_volume_e8 when both present"
            }
            Self::TradeCountNonNegative => "trade_count >= 0 when present",
            Self::DecimalPrecision => "decimal128_38_8 value fits precision 38",
            Self::MarkSourceName => "mark_source is one of the four MarkSource names",
            Self::TradeVolumeNonNegative => {
                "taker_buy_volume_e8 >= 0 and taker_sell_volume_e8 >= 0"
            }
            Self::CvdIsDelta => "cvd_e8 = taker_buy_volume_e8 - taker_sell_volume_e8",
            Self::AggTradeIdSpan => {
                "agg_trade_count >= 1, 0 <= first_agg_trade_id <= last_agg_trade_id and last - first + 1 = agg_trade_count"
            }
            Self::SampleInsideMinute => {
                "open_time <= sample_time < open_time + interval_us and sample_time <= available_at"
            }
            Self::OpenInterestNonNegative => "open_interest_e8 >= 0",
            Self::PremiumPricePositive => "mark_e8 > 0 and index_e8 > 0",
            Self::BasisIsDelta => "basis_e8 = mark_e8 - index_e8",
            Self::SampleSourceName => "sample_source is MARK_SAMPLED or MARK_WS",
            Self::AvailableBeforeStaging => {
                "live capture (RECEIVED_AT): available_at <= created_at_us of the staging job"
            }
            Self::FundingTimeInsideMinute => {
                "open_time < funding_time <= open_time + interval_us and funding_time <= available_at"
            }
            Self::FundingIntervalHours => "1 <= funding_interval_hours <= 24",
            Self::SnapshotOnFiveMinutes => {
                "open_time is a whole 5-minute UTC boundary (open_time % 300000000 == 0)"
            }
            Self::RatioPositive => {
                "global_long_short_ratio_e8 > 0 and top_position_long_short_ratio_e8 > 0"
            }
            Self::MaxLeverageRange => "1 <= max_leverage <= 200",
        }
    }
}

impl fmt::Display for RowRule {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.text())
    }
}

#[derive(Debug, thiserror::Error)]
pub enum LakeError {
    #[error("io at {path}: {source}")]
    Io {
        path: PathBuf,
        #[source]
        source: io::Error,
    },
    #[error("arrow at {path}: {source}")]
    Arrow {
        path: PathBuf,
        #[source]
        source: arrow::error::ArrowError,
    },
    #[error("parquet at {path}: {source}")]
    Parquet {
        path: PathBuf,
        #[source]
        source: parquet::errors::ParquetError,
    },
    #[error(transparent)]
    Retention(#[from] RetentionError),
    #[error("canonical encoding: {0}")]
    Canonical(#[from] CanonicalError),
    #[error(
        "lake schema of {stream} refused at boot: {reason} (ARCHITECTURE.md §3-3 · §10-5, T111)"
    )]
    SchemaContract { stream: String, reason: String },
    #[error(
        "stream {name:?} is not a registered lake stream (bars_1m = R1, mark_1m = R3; ARCHITECTURE.md §3-3, T111)"
    )]
    UnregisteredStream { name: String },
    #[error(
        "{path}: column `{column}` has Arrow type {data_type}: {reason} (ARCHITECTURE.md §10-5)"
    )]
    ForbiddenArrowType {
        path: PathBuf,
        column: String,
        data_type: String,
        reason: String,
    },
    #[error(
        "{path}: time column `{column}` has Arrow type {data_type}, not Timestamp(Microsecond, \"UTC\") (an Int64 time column is refused, ARCHITECTURE.md §5-3)"
    )]
    TimeColumnNotTimestamp {
        path: PathBuf,
        column: String,
        data_type: String,
    },
    #[error(
        "{path}: time column `{column}` has timezone {tz:?}; only \"UTC\" and \"+00:00\" are accepted (ARCHITECTURE.md §5-3)"
    )]
    UnsupportedTimezone {
        path: PathBuf,
        column: String,
        tz: String,
    },
    #[error("{path}: Arrow schema differs from lake schema {schema}: {reason}")]
    SchemaMismatch {
        path: PathBuf,
        schema: String,
        reason: String,
    },
    #[error("staging job {path}: `{field}` {reason}")]
    JobInvalid {
        path: PathBuf,
        field: String,
        reason: String,
    },
    #[error("staged file {path}: {field} is {actual}, job.json says {expected}")]
    StagedFileMismatch {
        path: PathBuf,
        field: String,
        expected: String,
        actual: String,
    },
    #[error("{path} row {row}: breaks row rule `{rule}` ({detail})")]
    RowRule {
        path: PathBuf,
        row: u64,
        rule: RowRule,
        detail: String,
    },
    #[error(
        "row (open_time_us={open_time_us}, revision={revision}) differs from the lake row of the same key in {existing}: a correction must be a higher revision; job refused"
    )]
    KeyConflict {
        open_time_us: i64,
        revision: i32,
        existing: String,
    },
    #[error(
        "revision {revision} of open_time_us {open_time_us} in {partition} is not available after the revision before it (available_at must strictly increase with revision, T115); job refused"
    )]
    RevisionNotLater {
        open_time_us: i64,
        revision: i32,
        partition: String,
    },
    #[error(
        "job {job_id} was applied with staged_digest {recorded}; its staging directory now holds {staged}: refused (the applied content and the staged content differ)"
    )]
    AppliedJobChanged {
        job_id: String,
        recorded: String,
        staged: String,
    },
    #[error(
        "storage zone {zone} caps the lake at {cap_bytes} bytes: listed lake bytes {lake_bytes} + planned write {planned_bytes} exceed it; new ingest refused (ARCHITECTURE.md §3-0 DP-5, row f on_cap)"
    )]
    ZoneCapExceeded {
        zone: String,
        cap_bytes: u64,
        lake_bytes: u64,
        planned_bytes: u64,
    },
    #[error(
        "storage zone {zone} caps lake staging at {cap_bytes} bytes: staged bytes {staging_bytes} + planned write {planned_bytes} exceed it; new staging job refused (row g on_cap)"
    )]
    StagingZoneFull {
        zone: String,
        cap_bytes: u64,
        staging_bytes: u64,
        planned_bytes: u64,
    },
    /// ARCHITECTURE.md §3-7 W4/W5: only ledger P0/P1, protection and Tape write; rollups stop.
    #[error("watermark {watermark:?}: lake staging writes are stopped (ARCHITECTURE.md §3-7 W4)")]
    WatermarkStop { watermark: crate::ledger::Watermark },
    #[error("live staging request refused: {reason}")]
    LiveStagingInvalid { reason: String },
    #[error("series {series}: {reason}")]
    SeriesContract { series: String, reason: String },
    #[error("lake manifest {path}: {reason}")]
    ManifestInvalid { path: PathBuf, reason: String },
    #[error("lake file {path} disagrees with its manifest record: {reason}")]
    IntegrityMismatch { path: PathBuf, reason: String },
    #[error(
        "{path} exists, the manifest does not list it and its bytes differ from the file this write produces (sha256 {actual}, expected {expected}); nothing was published"
    )]
    UnlistedDestination {
        path: PathBuf,
        expected: String,
        actual: String,
    },
    #[error(
        "new lake files failed re-verification: {}; the manifest was not swapped and the staging job is kept",
        .reasons.join("; ")
    )]
    IngestVerifyFailed { reasons: Vec<String> },
    #[error(
        "compaction of {partition} would change content_root {before} -> {after}; nothing was published"
    )]
    CompactionChangedContent {
        partition: String,
        before: String,
        after: String,
    },
    #[error("read of {symbol} [{t0_us}, {t1_us}) refused by the read guard: {reason}")]
    ReadRefused {
        symbol: Symbol,
        t0_us: i64,
        t1_us: i64,
        reason: String,
    },
    #[error("read window [{t0_us}, {t1_us}) is empty or inverted")]
    InvalidReadWindow { t0_us: i64, t1_us: i64 },
    #[error("lake series {venue}/{symbol}/{stream} is not in manifest generation {generation}")]
    SeriesMissing {
        venue: String,
        symbol: Symbol,
        stream: String,
        generation: i64,
    },
    #[error(
        "read of {symbol}/{stream} from {t0_us} needs history before the series coverage start {coverage_start_us} (T05: never a silent partial read)"
    )]
    InsufficientHistory {
        symbol: Symbol,
        stream: String,
        t0_us: i64,
        coverage_start_us: i64,
    },
    #[error(
        "read of {symbol}/{stream} meets [{missing_t0_us}, {missing_t1_us}), a span no applied job window covers: uncollected, not GAP/NO_TRADE"
    )]
    NotCollected {
        symbol: Symbol,
        stream: String,
        missing_t0_us: i64,
        missing_t1_us: i64,
    },
    #[error("{error}; removing the in-flight directory {path} also failed: {cleanup}")]
    InflightCleanup {
        error: Box<LakeError>,
        path: PathBuf,
        cleanup: String,
    },
}

impl LakeError {
    pub(crate) fn io(path: &Path) -> impl FnOnce(io::Error) -> LakeError + '_ {
        move |source| LakeError::Io {
            path: path.to_path_buf(),
            source,
        }
    }

    pub(crate) fn arrow(path: &Path) -> impl FnOnce(arrow::error::ArrowError) -> LakeError + '_ {
        move |source| LakeError::Arrow {
            path: path.to_path_buf(),
            source,
        }
    }

    pub(crate) fn parquet(
        path: &Path,
    ) -> impl FnOnce(parquet::errors::ParquetError) -> LakeError + '_ {
        move |source| LakeError::Parquet {
            path: path.to_path_buf(),
            source,
        }
    }

    pub(crate) fn manifest(path: &Path) -> impl FnOnce(String) -> LakeError + '_ {
        move |reason| LakeError::ManifestInvalid {
            path: path.to_path_buf(),
            reason,
        }
    }
}
