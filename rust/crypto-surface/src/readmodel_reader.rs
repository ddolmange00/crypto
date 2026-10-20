//! Immutable Arrow generation reader. No access to owners or trading state.
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::sync::{Arc, RwLock};

use arrow::array::{
    Array, BooleanArray, Decimal128Array, Int32Array, Int64Array, ListArray, StringArray,
    TimestampMicrosecondArray, UInt64Array,
};
use arrow::datatypes::{DataType, TimeUnit};
use arrow::ipc::reader::FileReader;
use crypto_domain::readmodel::{ColumnType, columns};
use serde::Serialize;
use serde_json::{Map, Value};

pub use crypto_domain::readmodel::AXES;

#[derive(Debug, Clone, Copy)]
pub struct ReaderLimits {
    pub max_file_bytes: u64,
    pub max_rows: usize,
    pub max_columns: usize,
    pub max_text_bytes: usize,
}
impl Default for ReaderLimits {
    fn default() -> Self {
        // Storage contract Z6; decode sublimits are unverified initial admission budgets.
        Self {
            max_file_bytes: 50 << 20,
            max_rows: 50_000,
            max_columns: 128,
            max_text_bytes: 8 << 20,
        }
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct ReadmodelSnapshot {
    pub axis: String,
    pub schema: String,
    #[serde(rename = "gen")]
    pub generation: u64,
    pub as_of: i64,
    pub state: String,
    pub reason_codes: Vec<String>,
    pub policy_fingerprint: String,
    pub ledger_ref: String,
    pub readmodel_path: String,
    pub rows: Vec<Value>,
}

#[derive(Debug, Clone)]
pub struct SurfaceError {
    pub code: &'static str,
    pub message: String,
}
impl SurfaceError {
    pub fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}
impl fmt::Display for SurfaceError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.code, self.message)
    }
}
impl std::error::Error for SurfaceError {}

#[derive(Clone)]
pub struct ReadmodelReader {
    root: PathBuf,
    limits: ReaderLimits,
    cache: Arc<RwLock<BTreeMap<String, Arc<ReadmodelSnapshot>>>>,
}
impl ReadmodelReader {
    pub fn new(root: impl Into<PathBuf>, limits: ReaderLimits) -> Self {
        Self {
            root: root.into(),
            limits,
            cache: Arc::new(RwLock::new(BTreeMap::new())),
        }
    }
    pub fn latest_generation(&self, axis: &str) -> Result<u64, SurfaceError> {
        self.latest_path(axis).map(|(generation, _)| generation)
    }
    pub fn load(&self, axis: &str) -> Result<Arc<ReadmodelSnapshot>, SurfaceError> {
        let (generation, path) = self.latest_path(axis)?;
        if let Some(cached) = self
            .cache
            .read()
            .map_err(|_| SurfaceError::new("READER_BUSY", "cache unavailable"))?
            .get(axis)
        {
            if cached.generation > generation {
                return Err(SurfaceError::new(
                    "GENERATION_REGRESSION",
                    "published generation moved backward",
                ));
            }
            if cached.generation == generation {
                return Ok(Arc::clone(cached));
            }
        }
        let snapshot = Arc::new(read_snapshot(&path, axis, generation, self.limits)?);
        let mut cache = self
            .cache
            .write()
            .map_err(|_| SurfaceError::new("READER_BUSY", "cache unavailable"))?;
        // A slower concurrent read cannot replace a more recent generation.
        if cache
            .get(axis)
            .is_none_or(|current| current.generation < generation)
        {
            cache.insert(axis.to_owned(), Arc::clone(&snapshot));
        }
        Ok(snapshot)
    }
    fn latest_path(&self, axis: &str) -> Result<(u64, PathBuf), SurfaceError> {
        if !AXES.contains(&axis) {
            return Err(SurfaceError::new(
                "AXIS_UNSUPPORTED",
                "axis is outside the readmodel registry",
            ));
        }
        let root = fs::canonicalize(&self.root).map_err(|_| {
            SurfaceError::new("PROJECTION_UNAVAILABLE", "readmodel root is unavailable")
        })?;
        let directory = fs::canonicalize(root.join(axis)).map_err(|_| {
            SurfaceError::new(
                "PROJECTION_UNAVAILABLE",
                format!("{axis} has no published projection"),
            )
        })?;
        if directory.parent() != Some(root.as_path()) {
            return Err(SurfaceError::new(
                "PATH_REFUSED",
                "axis escaped readmodel root",
            ));
        }
        let mut latest = None;
        for (count, entry) in fs::read_dir(&directory)
            .map_err(|_| SurfaceError::new("PROJECTION_UNAVAILABLE", "axis directory unreadable"))?
            .enumerate()
        {
            if count >= 32 {
                return Err(SurfaceError::new(
                    "DECODE_BUDGET",
                    "axis directory exceeds generation scan budget",
                ));
            }
            let entry = entry.map_err(|_| {
                SurfaceError::new("PROJECTION_UNAVAILABLE", "directory entry unreadable")
            })?;
            let name = entry.file_name();
            let Some(generation) = parse_generation(&name.to_string_lossy()) else {
                continue;
            };
            let kind = entry
                .file_type()
                .map_err(|_| SurfaceError::new("PROJECTION_INVALID", "file type unreadable"))?;
            if !kind.is_file() {
                return Err(SurfaceError::new(
                    "PATH_REFUSED",
                    "generation is not a regular file",
                ));
            }
            if latest
                .as_ref()
                .is_none_or(|(current, _)| generation > *current)
            {
                latest = Some((generation, entry.path()));
            }
        }
        latest.ok_or_else(|| {
            SurfaceError::new(
                "PROJECTION_UNAVAILABLE",
                format!("{axis} has no published generation"),
            )
        })
    }
}

fn parse_generation(name: &str) -> Option<u64> {
    let digits = name.strip_prefix("gen-")?.strip_suffix(".arrow")?;
    if digits.is_empty()
        || (digits.len() > 1 && digits.starts_with('0'))
        || !digits.bytes().all(|v| v.is_ascii_digit())
    {
        return None;
    }
    digits.parse().ok()
}

fn read_snapshot(
    path: &Path,
    axis: &str,
    generation: u64,
    limits: ReaderLimits,
) -> Result<ReadmodelSnapshot, SurfaceError> {
    let file = File::open(path)
        .map_err(|_| SurfaceError::new("PROJECTION_UNAVAILABLE", "generation unreadable"))?;
    let bytes = file
        .metadata()
        .map_err(|_| SurfaceError::new("PROJECTION_INVALID", "file metadata unreadable"))?
        .len();
    if bytes > limits.max_file_bytes {
        return Err(SurfaceError::new(
            "DECODE_BUDGET",
            "generation exceeds byte budget",
        ));
    }
    let reader = FileReader::try_new(file, None)
        .map_err(|_| SurfaceError::new("PROJECTION_INVALID", "invalid Arrow IPC generation"))?;
    let schema = reader.schema();
    let metadata = schema.metadata();
    let value = |name: &str| {
        metadata
            .get(name)
            .cloned()
            .ok_or_else(|| SurfaceError::new("PROJECTION_INVALID", format!("missing {name}")))
    };
    let expected_schema = format!("readmodel.{axis}.v1");
    let schema_id = value("readmodel_schema")?;
    if schema_id != expected_schema {
        return Err(SurfaceError::new(
            "SCHEMA_UNSUPPORTED",
            "readmodel major is unsupported",
        ));
    }
    if value("encoding")? != "typed-columns.v1" {
        return Err(SurfaceError::new(
            "SCHEMA_UNSUPPORTED",
            "projection encoding unsupported",
        ));
    }
    if generation > 9_007_199_254_740_991
        || value("readmodel_axis")? != axis
        || value("generation")?.parse::<u64>().ok() != Some(generation)
    {
        return Err(SurfaceError::new(
            "PROJECTION_INVALID",
            "generation identity differs from file",
        ));
    }
    let as_of = value("as_of_us")?
        .parse::<i64>()
        .map_err(|_| SurfaceError::new("PROJECTION_INVALID", "invalid as_of_us"))?;
    let state = value("state")?;
    if !["READY", "EMPTY", "STALE", "UNSUPPORTED"].contains(&state.as_str()) {
        return Err(SurfaceError::new(
            "PROJECTION_INVALID",
            "unknown projection state",
        ));
    }
    let reason_codes: Vec<String> = serde_json::from_str(&value("reason_codes")?)
        .map_err(|_| SurfaceError::new("PROJECTION_INVALID", "invalid reason codes"))?;
    if schema.fields().len() > limits.max_columns {
        return Err(SurfaceError::new("DECODE_BUDGET", "too many columns"));
    }
    let definition =
        columns(axis).ok_or_else(|| SurfaceError::new("AXIS_UNSUPPORTED", "axis unregistered"))?;
    // Original map.v1 and whynot.v1 files have these exact prefixes. Attributes
    // that were not projected then remain null, never synthetic candidate evidence.
    // map.v1 11 = view attributes before the trend rows (`kind` onward) were appended;
    // map.v1 26 = before the v60 view strength columns (`top_tf` onward).
    // 2026-10-19 generation (surface deploys first, so it reads the engine v59 files and the
    // unreleased v60~v63 map): map.v1 35 = before `members_m15`; cardbook.v1 53 = before
    // `anchor_line` · `score_*`; whynot.v1 45 = before the D-67 `DAILY_ENTRY` columns;
    // capital.v1 28 = before the `PERFORMANCE` · `EXPOSURE` columns.
    // No other truncated, reordered or partially upgraded schema is accepted.
    let legacy_prefix = match (axis, schema.fields().len()) {
        ("map", 8) => Some(8),
        ("map", 11) => Some(11),
        ("map", 26) => Some(26),
        ("map", 35) => Some(35),
        ("cardbook", 53) => Some(53),
        ("whynot", 22) => Some(22),
        ("whynot", 45) => Some(45),
        ("capital", 28) => Some(28),
        _ => None,
    };
    if schema.fields().len() != definition.len() && legacy_prefix.is_none() {
        return Err(SurfaceError::new(
            "SCHEMA_UNSUPPORTED",
            "projection columns differ from domain schema",
        ));
    }
    for (field, column) in schema.fields().iter().zip(definition) {
        let expected = match column.kind {
            ColumnType::Text => DataType::Utf8,
            ColumnType::Integer => DataType::Int64,
            ColumnType::Unsigned => DataType::UInt64,
            ColumnType::Boolean => DataType::Boolean,
        };
        if field.name() != column.name
            || field.data_type() != &expected
            || field.is_nullable() != (column.name != "key")
        {
            return Err(SurfaceError::new(
                "SCHEMA_UNSUPPORTED",
                "projection column contract differs from domain schema",
            ));
        }
    }
    let mut rows = Vec::new();
    let mut keys = BTreeSet::new();
    let mut text_bytes = metadata
        .iter()
        .try_fold(0_usize, |total, (key, value)| {
            total.checked_add(key.len() + value.len())
        })
        .ok_or_else(|| SurfaceError::new("DECODE_BUDGET", "metadata text overflow"))?;
    if text_bytes > limits.max_text_bytes {
        return Err(SurfaceError::new(
            "DECODE_BUDGET",
            "metadata exceeds text budget",
        ));
    }
    for batch in reader {
        let batch =
            batch.map_err(|_| SurfaceError::new("PROJECTION_INVALID", "Arrow batch unreadable"))?;
        if rows.len().saturating_add(batch.num_rows()) > limits.max_rows {
            return Err(SurfaceError::new("DECODE_BUDGET", "too many rows"));
        }
        for row in 0..batch.num_rows() {
            let mut record = Map::new();
            for (field, column) in schema.fields().iter().zip(batch.columns()) {
                let value = decode_value(column.as_ref(), row, limits)?;
                text_bytes = text_bytes
                    .checked_add(field.name().len() + value.as_str().map_or(0, str::len))
                    .ok_or_else(|| SurfaceError::new("DECODE_BUDGET", "row text overflow"))?;
                if text_bytes > limits.max_text_bytes {
                    return Err(SurfaceError::new(
                        "DECODE_BUDGET",
                        "rows exceed text budget",
                    ));
                }
                record.insert(field.name().clone(), value);
            }
            if let Some(prefix) = legacy_prefix {
                for column in &definition[prefix..] {
                    text_bytes = text_bytes
                        .checked_add(column.name.len())
                        .ok_or_else(|| SurfaceError::new("DECODE_BUDGET", "row text overflow"))?;
                    if text_bytes > limits.max_text_bytes {
                        return Err(SurfaceError::new(
                            "DECODE_BUDGET",
                            "rows exceed text budget",
                        ));
                    }
                    record.insert(column.name.to_string(), Value::Null);
                }
            }
            let row_key = record
                .get("key")
                .and_then(Value::as_str)
                .filter(|v| !v.is_empty())
                .ok_or_else(|| SurfaceError::new("PROJECTION_INVALID", "invalid row key"))?;
            if !keys.insert(row_key.to_owned()) {
                return Err(SurfaceError::new("PROJECTION_INVALID", "duplicate row key"));
            }
            rows.push(Value::Object(record));
        }
    }
    if state == "EMPTY" && !rows.is_empty() {
        return Err(SurfaceError::new(
            "PROJECTION_INVALID",
            "projection state and row count disagree",
        ));
    }
    if !(0..=9_007_199_254_740_991).contains(&as_of)
        || (["STALE", "UNSUPPORTED"].contains(&state.as_str()) && reason_codes.is_empty())
    {
        return Err(SurfaceError::new(
            "PROJECTION_INVALID",
            "invalid projection time or absent state reason",
        ));
    }
    Ok(ReadmodelSnapshot {
        axis: axis.to_owned(),
        schema: schema_id,
        generation,
        as_of,
        state,
        reason_codes,
        policy_fingerprint: value("policy_fingerprint")?,
        ledger_ref: value("ledger_ref")?,
        readmodel_path: format!("{axis}/gen-{generation}.arrow"),
        rows,
    })
}

fn decode_value(
    array: &dyn Array,
    row: usize,
    limits: ReaderLimits,
) -> Result<Value, SurfaceError> {
    if array.is_null(row) {
        return Ok(Value::Null);
    }
    macro_rules! scalar {
        ($kind:ty) => {
            array
                .as_any()
                .downcast_ref::<$kind>()
                .ok_or_else(|| {
                    SurfaceError::new("PROJECTION_INVALID", "Arrow column type differs")
                })?
                .value(row)
        };
    }
    Ok(match array.data_type() {
        DataType::Utf8 => {
            let text = scalar!(StringArray);
            if text.len() > limits.max_text_bytes {
                return Err(SurfaceError::new(
                    "DECODE_BUDGET",
                    "cell exceeds text budget",
                ));
            }
            Value::String(text.to_owned())
        }
        DataType::Boolean => Value::Bool(scalar!(BooleanArray)),
        DataType::Int32 => Value::from(scalar!(Int32Array)),
        // Generation/time counters fit the JavaScript safe range; monetary e8/e16 use strings.
        DataType::Int64 => {
            let value = scalar!(Int64Array);
            if value.unsigned_abs() > 9_007_199_254_740_991 {
                return Err(SurfaceError::new(
                    "PROJECTION_INVALID",
                    "integer exceeds JSON exact range",
                ));
            }
            Value::from(value)
        }
        DataType::UInt64 => {
            let value = scalar!(UInt64Array);
            if value > 9_007_199_254_740_991 {
                return Err(SurfaceError::new(
                    "PROJECTION_INVALID",
                    "counter exceeds JSON exact range",
                ));
            }
            Value::from(value)
        }
        DataType::Timestamp(TimeUnit::Microsecond, Some(zone)) if zone.as_ref() == "UTC" => {
            Value::from(scalar!(TimestampMicrosecondArray))
        }
        DataType::Decimal128(_, scale) => {
            Value::String(format_decimal(scalar!(Decimal128Array), *scale))
        }
        DataType::List(field) if field.data_type() == &DataType::Utf8 => {
            let list = array
                .as_any()
                .downcast_ref::<ListArray>()
                .ok_or_else(|| SurfaceError::new("PROJECTION_INVALID", "invalid list column"))?
                .value(row);
            if list.len() > limits.max_rows {
                return Err(SurfaceError::new(
                    "DECODE_BUDGET",
                    "list exceeds item budget",
                ));
            }
            Value::Array(
                (0..list.len())
                    .map(|index| decode_value(list.as_ref(), index, limits))
                    .collect::<Result<_, _>>()?,
            )
        }
        _ => {
            return Err(SurfaceError::new(
                "SCHEMA_UNSUPPORTED",
                "Arrow column type is unsupported",
            ));
        }
    })
}

fn format_decimal(value: i128, scale: i8) -> String {
    let sign = if value < 0 { "-" } else { "" };
    let digits = value.unsigned_abs().to_string();
    if scale <= 0 {
        return format!(
            "{sign}{digits}{}",
            "0".repeat(usize::from(scale.unsigned_abs()))
        );
    }
    let scale = scale as usize;
    let digits = if digits.len() <= scale {
        format!("{}{}", "0".repeat(scale + 1 - digits.len()), digits)
    } else {
        digits
    };
    let cut = digits.len() - scale;
    format!("{sign}{}.{}", &digits[..cut], &digits[cut..])
}
