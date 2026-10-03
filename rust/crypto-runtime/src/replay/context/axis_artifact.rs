//! Shared I47 JSON artifact checks. Validate file order BEFORE PIT cutting; never sort bad input.
use crate::replay::ReplayError;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_scenario::data_axes::AxisRow;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use std::path::Path;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoadedAxis<R> {
    pub rows: Vec<R>,
    pub digest: Digest32,
}
#[derive(Deserialize)]
pub(crate) struct AxisDocument<R> {
    pub schema: String,
    pub symbol: Option<String>,
    pub rows: Vec<R>,
}
pub(crate) fn refuse(detail: impl ToString) -> ReplayError {
    ReplayError::Manifest {
        rule: "I47 data axis",
        detail: detail.to_string(),
    }
}
pub(crate) fn read_document<R: DeserializeOwned>(
    path: &Path,
    schema: &str,
    symbol: Option<&str>,
) -> Result<AxisDocument<R>, ReplayError> {
    let bytes = std::fs::read(path).map_err(|source| ReplayError::Io {
        path: path.to_path_buf(),
        source,
    })?;
    let doc: AxisDocument<R> = serde_json::from_slice(&bytes)?;
    if doc.schema != schema || doc.symbol.as_deref() != symbol {
        return Err(refuse(format!(
            "{}: schema/symbol mismatch",
            path.display()
        )));
    }
    Ok(doc)
}
pub(crate) fn load_axis<R: AxisRow + DeserializeOwned + Serialize>(
    path: &Path,
    schema: &str,
    symbol: Option<&str>,
    window_end: i64,
    validate: impl Fn(&R) -> bool,
) -> Result<LoadedAxis<R>, ReplayError> {
    let mut doc = read_document::<R>(path, schema, symbol)?;
    for (index, row) in doc.rows.iter().enumerate() {
        if row.available_at() < row.at()
            || !validate(row)
            || (index > 0 && row.at() <= doc.rows[index - 1].at())
        {
            return Err(refuse(format!(
                "{}: invalid/unordered row {index}",
                path.display()
            )));
        }
    }
    doc.rows.retain(|r| r.available_at().0 <= window_end);
    let digest = canonical_digest("crypto.v3.I47AxisArtifact.v1", &(schema, symbol, &doc.rows))?;
    Ok(LoadedAxis {
        rows: doc.rows,
        digest,
    })
}
