//! Lake schemas and the closed set of lake streams (ARCHITECTURE.md §3-3 · §5-3 · §10-5, T111).
//!
//! A lake stream exists only as a [`LakeStream`] value, and the enum has one variant per lake
//! schema file in `rust/crypto-domain/schemas/lake/` whose registry stream stores into storage row
//! `f`: a stream outside the registry has no value, hence no lake handle, no path and no reader
//! (compile time: the `const` assertion below; run time: [`LakeStream::parse`] refuses every other
//! name). The schema files are embedded with `include_bytes!`, their file sha256 is
//! `lake_schema_sha256`, and [`parse_lake_schema`] refuses a file that disagrees with the registry
//! or with the columns this code reads and writes ("스키마 불일치면 부팅 실패").
use std::collections::BTreeMap;
use std::sync::Arc;

use arrow::datatypes::{DataType, Field, Schema, SchemaRef, TimeUnit};
use crypto_domain::canonical::encode_hex;
use crypto_domain::stream_registry::{STREAM_REGISTRY, find_stream};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::{LabelSemantics, Tf};
use parquet::basic::ZstdLevel;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use super::error::LakeError;
use crate::retention::RetentionClass;

/// Storage contract row of the lake (ARCHITECTURE.md §3-2 row f).
pub const LAKE_STORE_ROW: &str = "f";
/// The only key of every lake schema: sort key = unique key = (open_time, revision).
pub const LAKE_KEY_COLUMNS: [&str; 2] = ["open_time", "revision"];
const TIMESTAMP_US_UTC: &str = "timestamp_us_utc";
const INTERVAL_RULE_HALF_OPEN: &str = "HALF_OPEN";
const PARTITION_BY: &str = "UTC calendar month of open_time";
const FILE_NAME_TEMPLATE: &str = "part-<gen:06>-<seq:04>.parquet";
const ZSTD_CODEC: &str = "zstd";

const BAR_OHLCV_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/bar_ohlcv.v1.json");
const MARK_OHLC_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/mark_ohlc.v1.json");
const AGG_TRADE_FLOW_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/agg_trade_flow.v1.json");
const OPEN_INTEREST_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/open_interest.v1.json");
const PREMIUM_INDEX_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/premium_index.v1.json");
const FUNDING_RATE_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/funding_rate.v1.json");
const POSITIONING_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/positioning.v1.json");
const OPEN_INTEREST_HIST_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/open_interest_hist.v1.json");
const HL_ASSET_CTX_SCHEMA: &[u8] =
    include_bytes!("../../../crypto-domain/schemas/lake/hl_asset_ctx.v1.json");

/// A lake stream: registered in `crypto_domain::stream_registry` and stored in row f.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum LakeStream {
    /// `bars_1m` = registry R1, schema `crypto.v3.lake.bar_ohlcv.v1`.
    Bars1m,
    /// `mark_1m` = registry R3, schema `crypto.v3.lake.mark_ohlc.v1`.
    Mark1m,
    /// `trades_1m` = registry R9 (1m rollup), schema `crypto.v3.lake.agg_trade_flow.v1`.
    Trades1m,
    /// `open_interest_1m` = registry R5, schema `crypto.v3.lake.open_interest.v1`.
    OpenInterest1m,
    /// `premium_1m` = registry R6, schema `crypto.v3.lake.premium_index.v1`.
    Premium1m,
    /// `funding_1m` = registry R4 settlements, schema `crypto.v3.lake.funding_rate.v1`.
    Funding1m,
    /// `positioning_1m` = registry R12, schema `crypto.v3.lake.positioning.v1`.
    Positioning1m,
    /// `open_interest_hist_1m` = registry R12 OI snapshots, schema
    /// `crypto.v3.lake.open_interest_hist.v1` (PLAN I38-b).
    OpenInterestHist1m,
    /// `hl_asset_ctx_1m` = registry R13 (venue `hyperliquid`), schema
    /// `crypto.v3.lake.hl_asset_ctx.v1` (PLAN I38-b).
    HlAssetCtx1m,
}

/// Column this code reads and writes: name, lake schema `arrow` type name, nullability.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ColumnSpec {
    pub name: &'static str,
    pub arrow: &'static str,
    pub nullable: bool,
}

const fn column(name: &'static str, arrow: &'static str, nullable: bool) -> ColumnSpec {
    ColumnSpec {
        name,
        arrow,
        nullable,
    }
}

/// `bar_ohlcv.v1` columns in file order (`crate::lake::rows::BarRow` decodes by this order).
pub const BAR_COLUMNS: [ColumnSpec; 12] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("open_e8", "int64", false),
    column("high_e8", "int64", false),
    column("low_e8", "int64", false),
    column("close_e8", "int64", false),
    column("volume_e8", "decimal128_38_8", false),
    column("quote_volume_e8", "decimal128_38_8", true),
    column("trade_count", "int64", true),
    column("taker_buy_volume_e8", "decimal128_38_8", true),
    column("taker_buy_quote_volume_e8", "decimal128_38_8", true),
];

/// `mark_ohlc.v1` columns in file order (`crate::lake::rows::MarkRow` decodes by this order).
pub const MARK_COLUMNS: [ColumnSpec; 8] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("open_e8", "int64", false),
    column("high_e8", "int64", false),
    column("low_e8", "int64", false),
    column("close_e8", "int64", false),
    column("mark_source", "utf8", false),
];

/// `agg_trade_flow.v1` columns in file order (`crate::lake::sample_rows::TradeRow`).
pub const TRADE_COLUMNS: [ColumnSpec; 9] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("taker_buy_volume_e8", "decimal128_38_8", false),
    column("taker_sell_volume_e8", "decimal128_38_8", false),
    column("cvd_e8", "decimal128_38_8", false),
    column("agg_trade_count", "int64", false),
    column("first_agg_trade_id", "int64", false),
    column("last_agg_trade_id", "int64", false),
];

/// `open_interest.v1` columns in file order (`crate::lake::sample_rows::OpenInterestRow`).
pub const OPEN_INTEREST_COLUMNS: [ColumnSpec; 5] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("sample_time", TIMESTAMP_US_UTC, false),
    column("open_interest_e8", "decimal128_38_8", false),
];

/// `premium_index.v1` columns in file order (`crate::lake::sample_rows::PremiumRow`).
pub const PREMIUM_COLUMNS: [ColumnSpec; 10] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("sample_time", TIMESTAMP_US_UTC, false),
    column("mark_e8", "int64", false),
    column("index_e8", "int64", false),
    column("basis_e8", "int64", false),
    column("last_funding_rate_e8", "int64", false),
    column("next_funding_time", TIMESTAMP_US_UTC, false),
    column("sample_source", "utf8", false),
];

/// `funding_rate.v1` columns in file order (`crate::lake::context_rows::FundingRow`).
pub const FUNDING_COLUMNS: [ColumnSpec; 6] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("funding_time", TIMESTAMP_US_UTC, false),
    column("funding_interval_hours", "int32", false),
    column("funding_rate_e8", "int64", false),
];

/// `positioning.v1` columns in file order (`crate::lake::context_rows::PositioningRow`).
pub const POSITIONING_COLUMNS: [ColumnSpec; 5] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("global_long_short_ratio_e8", "int64", false),
    column("top_position_long_short_ratio_e8", "int64", false),
];

/// `open_interest_hist.v1` columns in file order (`crate::lake::context_rows::OpenInterestHistRow`).
pub const OPEN_INTEREST_HIST_COLUMNS: [ColumnSpec; 4] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("sum_open_interest_e8", "decimal128_38_8", false),
];

/// `hl_asset_ctx.v1` columns in file order (`crate::lake::hl_rows::HlAssetCtxRow`).
pub const HL_ASSET_CTX_COLUMNS: [ColumnSpec; 6] = [
    column("open_time", TIMESTAMP_US_UTC, false),
    column("revision", "int32", false),
    column("available_at", TIMESTAMP_US_UTC, false),
    column("sample_time", TIMESTAMP_US_UTC, false),
    column("open_interest_e8", "decimal128_38_8", false),
    column("max_leverage", "int32", false),
];

impl LakeStream {
    pub const ALL: [LakeStream; 9] = [
        LakeStream::Bars1m,
        LakeStream::Mark1m,
        LakeStream::Trades1m,
        LakeStream::OpenInterest1m,
        LakeStream::Premium1m,
        LakeStream::Funding1m,
        LakeStream::Positioning1m,
        LakeStream::OpenInterestHist1m,
        LakeStream::HlAssetCtx1m,
    ];

    /// Lake stream name (`table.stream`, path segment, manifest `stream`).
    pub const fn name(self) -> &'static str {
        match self {
            Self::Bars1m => "bars_1m",
            Self::Mark1m => "mark_1m",
            Self::Trades1m => "trades_1m",
            Self::OpenInterest1m => "open_interest_1m",
            Self::Premium1m => "premium_1m",
            Self::Funding1m => "funding_1m",
            Self::Positioning1m => "positioning_1m",
            Self::OpenInterestHist1m => "open_interest_hist_1m",
            Self::HlAssetCtx1m => "hl_asset_ctx_1m",
        }
    }

    /// Registry id (`table.registry_stream`, ARCHITECTURE.md §3-3).
    pub const fn registry_id(self) -> &'static str {
        match self {
            Self::Bars1m => "R1",
            Self::Mark1m => "R3",
            Self::Trades1m => "R9",
            Self::OpenInterest1m => "R5",
            Self::Premium1m => "R6",
            Self::Funding1m => "R4",
            Self::Positioning1m | Self::OpenInterestHist1m => "R12",
            Self::HlAssetCtx1m => "R13",
        }
    }

    /// Lake schema id (`schema` of the schema file, manifest `lake_schema`).
    pub const fn schema_id(self) -> &'static str {
        match self {
            Self::Bars1m => "crypto.v3.lake.bar_ohlcv.v1",
            Self::Mark1m => "crypto.v3.lake.mark_ohlc.v1",
            Self::Trades1m => "crypto.v3.lake.agg_trade_flow.v1",
            Self::OpenInterest1m => "crypto.v3.lake.open_interest.v1",
            Self::Premium1m => "crypto.v3.lake.premium_index.v1",
            Self::Funding1m => "crypto.v3.lake.funding_rate.v1",
            Self::Positioning1m => "crypto.v3.lake.positioning.v1",
            Self::OpenInterestHist1m => "crypto.v3.lake.open_interest_hist.v1",
            Self::HlAssetCtx1m => "crypto.v3.lake.hl_asset_ctx.v1",
        }
    }

    pub const fn columns(self) -> &'static [ColumnSpec] {
        match self {
            Self::Bars1m => &BAR_COLUMNS,
            Self::Mark1m => &MARK_COLUMNS,
            Self::Trades1m => &TRADE_COLUMNS,
            Self::OpenInterest1m => &OPEN_INTEREST_COLUMNS,
            Self::Premium1m => &PREMIUM_COLUMNS,
            Self::Funding1m => &FUNDING_COLUMNS,
            Self::Positioning1m => &POSITIONING_COLUMNS,
            Self::OpenInterestHist1m => &OPEN_INTEREST_HIST_COLUMNS,
            Self::HlAssetCtx1m => &HL_ASSET_CTX_COLUMNS,
        }
    }

    /// Embedded bytes of the schema file (their sha256 = `lake_schema_sha256`).
    pub const fn schema_bytes(self) -> &'static [u8] {
        match self {
            Self::Bars1m => BAR_OHLCV_SCHEMA,
            Self::Mark1m => MARK_OHLC_SCHEMA,
            Self::Trades1m => AGG_TRADE_FLOW_SCHEMA,
            Self::OpenInterest1m => OPEN_INTEREST_SCHEMA,
            Self::Premium1m => PREMIUM_INDEX_SCHEMA,
            Self::Funding1m => FUNDING_RATE_SCHEMA,
            Self::Positioning1m => POSITIONING_SCHEMA,
            Self::OpenInterestHist1m => OPEN_INTEREST_HIST_SCHEMA,
            Self::HlAssetCtx1m => HL_ASSET_CTX_SCHEMA,
        }
    }

    /// The stream named `name`; any other name is [`LakeError::UnregisteredStream`].
    pub fn parse(name: &str) -> Result<LakeStream, LakeError> {
        Self::ALL
            .into_iter()
            .find(|stream| stream.name() == name)
            .ok_or_else(|| LakeError::UnregisteredStream {
                name: name.to_string(),
            })
    }
}

/// Whether registry row `id` exists and stores into lake row f (the predicate of the compile-time
/// assertion below: a lake stream whose registry id fails it does not compile).
pub const fn is_lake_registry_stream(id: &str) -> bool {
    let mut index = 0;
    while index < STREAM_REGISTRY.len() {
        let spec = &STREAM_REGISTRY[index];
        if is_same_text(spec.id, id) && has_text(spec.storage.store_rows(), LAKE_STORE_ROW) {
            return true;
        }
        index += 1;
    }
    false
}

const fn is_same_text(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    let mut index = 0;
    while index < a.len() {
        if a[index] != b[index] {
            return false;
        }
        index += 1;
    }
    true
}

const fn has_text(items: &[&str], wanted: &str) -> bool {
    let mut index = 0;
    while index < items.len() {
        if is_same_text(items[index], wanted) {
            return true;
        }
        index += 1;
    }
    false
}

// T111 compile-time half: every lake stream is a registered stream stored in lake row f.
const _: () = {
    let mut index = 0;
    while index < LakeStream::ALL.len() {
        assert!(
            is_lake_registry_stream(LakeStream::ALL[index].registry_id()),
            "a lake stream must be a registry stream stored in row f (ARCHITECTURE.md §3-3, T111)"
        );
        index += 1;
    }
};

/// `empty_interval_semantics` of a venue (ARCHITECTURE.md §3-10): a missing minute is a data gap
/// (Binance bars and rollups), a minute without trades (Kraken), or a minute in which the event
/// stream had no event (settlements, 5m snapshots on the 1m grid; a missed event shows as an older
/// last event, PLAN I38-a); never a row.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum EmptyIntervalSemantics {
    Gap,
    NoTrade,
    NoEvent,
}

/// A validated lake schema.
#[derive(Debug, Clone)]
pub struct LakeSchema {
    pub stream: LakeStream,
    /// Hex sha256 of the schema file bytes.
    pub sha256: String,
    pub interval_us: i64,
    pub venues: Vec<Venue>,
    pub empty_interval: BTreeMap<Venue, EmptyIntervalSemantics>,
    pub zstd_level: i32,
    pub row_group_rows: usize,
    pub retention_class: RetentionClass,
    pub arrow_schema: SchemaRef,
}

impl LakeSchema {
    pub fn schema_id(&self) -> &'static str {
        self.stream.schema_id()
    }
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct SchemaDocument {
    #[serde(rename = "$id")]
    id_uri: String,
    schema: String,
    title: String,
    description: String,
    table: TableDocument,
    columns: Vec<ColumnDocument>,
    row_rules: Vec<String>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct TableDocument {
    stream: String,
    registry_stream: String,
    tf: Tf,
    interval_us: i64,
    label_semantics: LabelSemantics,
    interval_rule: String,
    empty_interval_semantics: BTreeMap<String, EmptyIntervalSemantics>,
    venues: Vec<Venue>,
    sort_key: Vec<String>,
    unique_key: Vec<String>,
    partition: String,
    partition_by: String,
    file_name: String,
    compression: CompressionDocument,
    row_group_rows: u64,
    retention_class: RetentionClass,
    store_row: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct CompressionDocument {
    codec: String,
    level: i32,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct ColumnDocument {
    name: String,
    arrow: String,
    nullable: bool,
    description: String,
}

/// The embedded schema of `stream`, validated.
pub fn load_lake_schema(stream: LakeStream) -> Result<LakeSchema, LakeError> {
    parse_lake_schema(stream, stream.schema_bytes())
}

/// Boot check of every lake schema: a schema file that disagrees with the registry or with this
/// code refuses every lake command.
pub fn validate_lake_schemas() -> Result<(), LakeError> {
    for stream in LakeStream::ALL {
        load_lake_schema(stream)?;
    }
    Ok(())
}

/// Parses and validates schema file `bytes` as the schema of `stream`.
pub fn parse_lake_schema(stream: LakeStream, bytes: &[u8]) -> Result<LakeSchema, LakeError> {
    let refuse = |reason: String| LakeError::SchemaContract {
        stream: stream.name().to_string(),
        reason,
    };
    let document: SchemaDocument =
        serde_json::from_slice(bytes).map_err(|e| refuse(e.to_string()))?;
    validate_schema_identity(stream, &document).map_err(refuse)?;
    validate_table(stream, &document.table).map_err(refuse)?;
    let empty_interval = build_empty_interval(&document.table).map_err(refuse)?;
    let zstd_level = document.table.compression.level;
    ZstdLevel::try_new(zstd_level).map_err(|e| refuse(format!("compression level: {e}")))?;
    let row_group_rows = usize::try_from(document.table.row_group_rows)
        .ok()
        .filter(|rows| *rows > 0)
        .ok_or_else(|| refuse("row_group_rows must be a positive usize".to_string()))?;
    let arrow_schema = build_arrow_schema(stream, &document.columns).map_err(refuse)?;
    if document.title.trim().is_empty()
        || document.description.trim().is_empty()
        || document.row_rules.is_empty()
    {
        return Err(refuse(
            "title, description and row_rules are required".to_string(),
        ));
    }
    Ok(LakeSchema {
        stream,
        sha256: encode_hex(&Sha256::digest(bytes)),
        interval_us: document.table.interval_us,
        venues: document.table.venues.clone(),
        empty_interval,
        zstd_level,
        row_group_rows,
        retention_class: document.table.retention_class,
        arrow_schema,
    })
}

fn validate_schema_identity(stream: LakeStream, document: &SchemaDocument) -> Result<(), String> {
    if document.schema != stream.schema_id() {
        return Err(format!(
            "schema {:?} is not {:?}",
            document.schema,
            stream.schema_id()
        ));
    }
    let short = stream
        .schema_id()
        .trim_start_matches("crypto.v3.lake.")
        .trim_end_matches(".v1");
    let expected_uri = format!("urn:crypto:v3:schema:lake:{short}:v1");
    if document.id_uri != expected_uri {
        return Err(format!("$id {:?} is not {expected_uri:?}", document.id_uri));
    }
    Ok(())
}

fn validate_table(stream: LakeStream, table: &TableDocument) -> Result<(), String> {
    if table.stream != stream.name() || table.registry_stream != stream.registry_id() {
        return Err(format!(
            "table.stream/registry_stream {:?}/{:?} are not {:?}/{:?}",
            table.stream,
            table.registry_stream,
            stream.name(),
            stream.registry_id()
        ));
    }
    let spec = find_stream(&table.registry_stream).ok_or_else(|| {
        format!(
            "registry stream {} is not registered",
            table.registry_stream
        )
    })?;
    if table.store_row != LAKE_STORE_ROW || !spec.storage.store_rows().contains(&LAKE_STORE_ROW) {
        return Err(format!(
            "store_row {:?} / registry storage {:?} do not store into lake row {LAKE_STORE_ROW}",
            table.store_row, spec.storage
        ));
    }
    let interval = Tf::M1.fixed_interval().map(|d| d.0);
    if table.tf != Tf::M1 || Some(table.interval_us) != interval {
        return Err(format!(
            "tf {:?} / interval_us {} are not M1 / {interval:?}",
            table.tf, table.interval_us
        ));
    }
    if table.label_semantics != LabelSemantics::Start
        || table.interval_rule != INTERVAL_RULE_HALF_OPEN
    {
        return Err("label_semantics must be START and interval_rule HALF_OPEN".to_string());
    }
    validate_layout(stream, table)
}

fn validate_layout(stream: LakeStream, table: &TableDocument) -> Result<(), String> {
    if table.sort_key != LAKE_KEY_COLUMNS || table.unique_key != LAKE_KEY_COLUMNS {
        return Err(format!(
            "sort_key {:?} / unique_key {:?} must both be {LAKE_KEY_COLUMNS:?}",
            table.sort_key, table.unique_key
        ));
    }
    let partition = format!("<venue>/<symbol>/{}/year=<yyyy>/month=<mm>", stream.name());
    if table.partition != partition
        || table.partition_by != PARTITION_BY
        || table.file_name != FILE_NAME_TEMPLATE
    {
        return Err(format!(
            "partition/partition_by/file_name must be {partition:?}/{PARTITION_BY:?}/{FILE_NAME_TEMPLATE:?}"
        ));
    }
    if table.compression.codec != ZSTD_CODEC {
        return Err(format!(
            "compression codec {:?} is not {ZSTD_CODEC}",
            table.compression.codec
        ));
    }
    Ok(())
}

fn build_empty_interval(
    table: &TableDocument,
) -> Result<BTreeMap<Venue, EmptyIntervalSemantics>, String> {
    let mut out = BTreeMap::new();
    for (name, semantics) in &table.empty_interval_semantics {
        let venue: Venue = serde_json::from_value(Value::String(name.clone()))
            .map_err(|_| format!("empty_interval_semantics names unknown venue {name:?}"))?;
        out.insert(venue, *semantics);
    }
    let mut venues = table.venues.clone();
    venues.sort();
    venues.dedup();
    let keys: Vec<Venue> = out.keys().copied().collect();
    if venues.is_empty() || venues.len() != table.venues.len() || keys != venues {
        return Err(format!(
            "venues {:?} must be unique, non-empty and equal the empty_interval_semantics keys {keys:?}",
            table.venues
        ));
    }
    Ok(out)
}

fn build_arrow_schema(stream: LakeStream, columns: &[ColumnDocument]) -> Result<SchemaRef, String> {
    let expected = stream.columns();
    let same = columns.len() == expected.len()
        && columns.iter().zip(expected).all(|(document, spec)| {
            document.name == spec.name
                && document.arrow == spec.arrow
                && document.nullable == spec.nullable
                && !document.description.trim().is_empty()
        });
    if !same {
        let names: Vec<(&str, &str, bool)> = columns
            .iter()
            .map(|c| (c.name.as_str(), c.arrow.as_str(), c.nullable))
            .collect();
        return Err(format!(
            "columns {names:?} differ from the columns this code reads and writes {expected:?}"
        ));
    }
    let fields = expected
        .iter()
        .map(|spec| {
            build_arrow_type(spec.arrow)
                .map(|data_type| Field::new(spec.name, data_type, spec.nullable))
                .ok_or_else(|| format!("arrow type {:?} is not a lake type", spec.arrow))
        })
        .collect::<Result<Vec<_>, _>>()?;
    Ok(Arc::new(Schema::new(fields)))
}

/// Arrow type of a lake schema `arrow` name.
fn build_arrow_type(name: &str) -> Option<DataType> {
    Some(match name {
        TIMESTAMP_US_UTC => DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into())),
        "int32" => DataType::Int32,
        "int64" => DataType::Int64,
        "decimal128_38_8" => DataType::Decimal128(38, 8),
        "utf8" => DataType::Utf8,
        _ => return None,
    })
}

/// Manifest/path name of a venue (its serde name, the lake directory name).
pub const fn venue_name(venue: Venue) -> &'static str {
    match venue {
        Venue::BinanceUm => "binance_um",
        Venue::Kraken => "kraken",
        Venue::Hyperliquid => "hyperliquid",
    }
}

/// Every venue a lake manifest can name (`manifest.v1.json` `venue`).
pub const LAKE_VENUES: [Venue; 3] = [Venue::BinanceUm, Venue::Kraken, Venue::Hyperliquid];

/// Venue of a manifest/path name.
pub fn parse_venue(name: &str) -> Option<Venue> {
    LAKE_VENUES
        .into_iter()
        .find(|venue| venue_name(*venue) == name)
}

/// `(symbol_rank, stream name)` — manifest series and seal order.
pub fn series_order_key(symbol: Symbol, stream: LakeStream) -> (u8, &'static str) {
    (crypto_domain::symbol::symbol_rank(symbol), stream.name())
}
