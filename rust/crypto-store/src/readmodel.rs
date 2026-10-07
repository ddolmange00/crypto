//! Bounded, single-writer typed Arrow generations for the read-only Desk (storage row c).
use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use crate::ledger::lock::{LedgerLock, create_ledger_lock};
use crate::ledger::{LockOwner, Watermark};
use crate::retention::budget::{FreeSpaceProbe, validate_storage_budget};
use crate::retention::policy::Preflight;
use arrow::array::{ArrayRef, BooleanArray, Int64Array, StringArray, UInt64Array};
use arrow::datatypes::{DataType, Field, Schema};
use arrow::ipc::writer::FileWriter;
use arrow::record_batch::RecordBatch;
use crypto_domain::readmodel::{AXES, AxisProjection, ColumnType, columns};

#[derive(Debug, thiserror::Error)]
#[error("readmodel projection: {0}")]
pub struct ReadModelError(pub String);
fn refuse(error: impl std::fmt::Display) -> ReadModelError {
    ReadModelError(error.to_string())
}

#[derive(Debug, Clone, Copy)]
pub struct ReadModelPolicy {
    /// ARCHITECTURE §3-2 row c: all axes combined, latest two generations each.
    pub max_total_bytes: u64,
    /// Bounded in-memory row validation; # unverified initial, locked by resident measurement.
    pub max_rows_per_axis: usize,
    pub max_text_bytes_per_axis: usize,
}
impl Default for ReadModelPolicy {
    fn default() -> Self {
        Self {
            max_total_bytes: 50 << 20,
            max_rows_per_axis: 50_000,
            max_text_bytes_per_axis: 8 << 20,
        }
    }
}

pub struct ReadModelWriter {
    root: PathBuf,
    policy: ReadModelPolicy,
    preflight: Preflight,
    free_space: Box<dyn FreeSpaceProbe + Send>,
    watermark: Watermark,
    _lock: LedgerLock,
}

impl ReadModelWriter {
    pub fn open(
        root: &Path,
        policy: ReadModelPolicy,
        preflight: Preflight,
        free_space: Box<dyn FreeSpaceProbe + Send>,
        owner: LockOwner,
    ) -> Result<Self, ReadModelError> {
        if policy.max_total_bytes == 0
            || policy.max_rows_per_axis == 0
            || policy.max_text_bytes_per_axis == 0
        {
            return Err(refuse("zero projection budget"));
        }
        fs::create_dir_all(root).map_err(refuse)?;
        let root = fs::canonicalize(root).map_err(refuse)?;
        let lock = create_ledger_lock(&root.join("projection-writer"), &owner).map_err(refuse)?;
        Ok(Self {
            root,
            policy,
            preflight,
            free_space,
            watermark: Watermark::W0,
            _lock: lock,
        })
    }
    pub fn set_watermark(&mut self, watermark: Watermark) {
        self.watermark = watermark;
    }

    /// Stage privately, fsync, then publish an immutable name. A failure never exposes partial IPC.
    pub fn publish(&mut self, projection: &AxisProjection) -> Result<u64, ReadModelError> {
        projection
            .validate(
                self.policy.max_rows_per_axis,
                self.policy.max_text_bytes_per_axis,
            )
            .map_err(refuse)?;
        if self.watermark != Watermark::W0 {
            return Err(refuse("projection shed by storage watermark"));
        }
        let directory = self.root.join(&projection.axis);
        fs::create_dir_all(&directory).map_err(refuse)?;
        if fs::canonicalize(&directory).map_err(refuse)?.parent() != Some(self.root.as_path()) {
            return Err(refuse("projection axis escapes root"));
        }
        let old = self.generations(&directory)?;
        let generation = old.last().map_or(Ok(1), |(n, _)| {
            n.checked_add(1)
                .ok_or_else(|| refuse("generation exhausted"))
        })?;
        let wire = encode_projection(projection, generation)?;
        let bytes = u64::try_from(wire.len()).map_err(refuse)?;
        // The staged file exists before old generations can retire. Budget that actual peak,
        // including any prior abandoned file, instead of subtracting future retirement early.
        if self
            .total_bytes()?
            .checked_add(bytes)
            .is_none_or(|n| n > self.policy.max_total_bytes)
        {
            return Err(refuse("combined projection staging cap exceeded"));
        }
        validate_storage_budget(self.free_space.as_ref(), &self.root, &self.preflight, bytes)
            .map_err(refuse)?;
        let staged = directory.join(format!(".gen-{generation}-{}.staged", std::process::id()));
        let final_path = directory.join(format!("gen-{generation}.arrow"));
        let result = (|| {
            let mut file = OpenOptions::new()
                .create_new(true)
                .write(true)
                .open(&staged)
                .map_err(refuse)?;
            std::io::Write::write_all(&mut file, &wire).map_err(refuse)?;
            file.sync_all().map_err(refuse)?;
            // A hard link is atomic and refuses an existing destination, including after a race.
            fs::hard_link(&staged, &final_path).map_err(refuse)?;
            drop(file);
            fs::remove_file(&staged).map_err(refuse)?;
            // Only our own bounded EPHEMERAL generation names are eligible for retirement.
            for (_, path) in old.iter().take(old.len().saturating_sub(1)) {
                fs::remove_file(path).map_err(refuse)?;
            }
            Ok(generation)
        })();
        if result.is_err() && staged.is_file() {
            let _ = fs::remove_file(&staged);
        }
        result
    }

    fn generations(&self, directory: &Path) -> Result<Vec<(u64, PathBuf)>, ReadModelError> {
        let mut files = Vec::new();
        for entry in fs::read_dir(directory).map_err(refuse)? {
            let entry = entry.map_err(refuse)?;
            let name = entry.file_name();
            let Some(name) = name.to_str() else {
                continue;
            };
            let Some(n) = name
                .strip_prefix("gen-")
                .and_then(|name| name.strip_suffix(".arrow"))
                .and_then(|n| n.parse::<u64>().ok())
            else {
                continue;
            };
            if n == 0 || !entry.file_type().map_err(refuse)?.is_file() {
                return Err(refuse("invalid generation file"));
            }
            files.push((n, entry.path()));
            if files.len() > self.policy.max_rows_per_axis {
                return Err(refuse("generation scan exceeds bound"));
            }
        }
        files.sort_by_key(|(n, _)| *n);
        Ok(files)
    }

    fn total_bytes(&self) -> Result<u64, ReadModelError> {
        let mut total = 0_u64;
        for axis in AXES {
            let directory = self.root.join(axis);
            if !directory.try_exists().map_err(refuse)? {
                continue;
            }
            if fs::canonicalize(&directory).map_err(refuse)?.parent() != Some(self.root.as_path()) {
                return Err(refuse("existing projection axis escapes root"));
            }
            let mut count = 0_usize;
            for entry in fs::read_dir(&directory).map_err(refuse)? {
                let entry = entry.map_err(refuse)?;
                count = count
                    .checked_add(1)
                    .ok_or_else(|| refuse("projection file count overflow"))?;
                if count > self.policy.max_rows_per_axis
                    || !entry.file_type().map_err(refuse)?.is_file()
                {
                    return Err(refuse("projection file owner/type/count differs"));
                }
                total = total
                    .checked_add(entry.metadata().map_err(refuse)?.len())
                    .ok_or_else(|| refuse("projection bytes overflow"))?;
            }
        }
        Ok(total)
    }
}

fn encode_projection(
    projection: &AxisProjection,
    generation: u64,
) -> Result<Vec<u8>, ReadModelError> {
    let columns = columns(&projection.axis).ok_or_else(|| refuse("unknown axis"))?;
    let mut metadata = HashMap::from([
        (
            "readmodel_schema".into(),
            format!("readmodel.{}.v1", projection.axis),
        ),
        ("readmodel_axis".into(), projection.axis.clone()),
        ("generation".into(), generation.to_string()),
        ("as_of_us".into(), projection.as_of_us.to_string()),
        ("state".into(), projection.state.as_str().into()),
        (
            "reason_codes".into(),
            serde_json::to_string(&projection.reason_codes).map_err(refuse)?,
        ),
        (
            "policy_fingerprint".into(),
            projection.policy_fingerprint.clone(),
        ),
        ("ledger_ref".into(), projection.ledger_ref.clone()),
    ]);
    metadata.insert("encoding".into(), "typed-columns.v1".into());
    let mut fields = Vec::with_capacity(columns.len());
    let mut arrays: Vec<ArrayRef> = Vec::with_capacity(columns.len());
    for column in columns {
        let values = projection.rows.iter().map(|row| row.get(column.name));
        let (kind, array): (DataType, ArrayRef) = match column.kind {
            ColumnType::Text => (
                DataType::Utf8,
                Arc::new(StringArray::from(
                    values
                        .map(|v| v.and_then(serde_json::Value::as_str))
                        .collect::<Vec<_>>(),
                )),
            ),
            ColumnType::Integer => (
                DataType::Int64,
                Arc::new(Int64Array::from(
                    values
                        .map(|v| v.and_then(serde_json::Value::as_i64))
                        .collect::<Vec<_>>(),
                )),
            ),
            ColumnType::Unsigned => (
                DataType::UInt64,
                Arc::new(UInt64Array::from(
                    values
                        .map(|v| v.and_then(serde_json::Value::as_u64))
                        .collect::<Vec<_>>(),
                )),
            ),
            ColumnType::Boolean => (
                DataType::Boolean,
                Arc::new(BooleanArray::from(
                    values
                        .map(|v| v.and_then(serde_json::Value::as_bool))
                        .collect::<Vec<_>>(),
                )),
            ),
        };
        fields.push(Field::new(column.name, kind, column.name != "key"));
        arrays.push(array);
    }
    let schema = Arc::new(Schema::new_with_metadata(fields, metadata));
    let batch = RecordBatch::try_new(Arc::clone(&schema), arrays).map_err(refuse)?;
    let mut wire = Vec::new();
    {
        let mut writer = FileWriter::try_new(&mut wire, &schema).map_err(refuse)?;
        writer.write(&batch).map_err(refuse)?;
        writer.finish().map_err(refuse)?;
    }
    Ok(wire)
}
