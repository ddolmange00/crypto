//! Arrow type allow-list (ARCHITECTURE.md §10-5) and the strict comparison of a staged Arrow IPC
//! schema or a lake Parquet file schema with a lake schema (§5-3: time columns are Timestamp(µs)
//! with zone "UTC" or "+00:00"; an Int64 time column is refused, C20-09).
use std::path::Path;

use arrow::datatypes::{DataType, Field, Schema, TimeUnit};
use crypto_domain::time::normalize_tz;

use super::error::LakeError;
use super::schema::LakeSchema;

/// Why `data_type` is outside the ARCHITECTURE.md §10-5 allow-list (`None` = allowed). A
/// Timestamp(µs) is allowed here whatever its zone; the zone is checked with `normalize_tz`.
fn find_forbidden_reason(column: &str, data_type: &DataType) -> Option<&'static str> {
    match data_type {
        DataType::Int8
        | DataType::Int16
        | DataType::Int32
        | DataType::Int64
        | DataType::Boolean
        | DataType::Utf8
        | DataType::Binary
        | DataType::FixedSizeBinary(32)
        | DataType::Decimal128(38, 8)
        | DataType::Timestamp(TimeUnit::Microsecond, Some(_)) => None,
        DataType::Float64 if column.ends_with("_f64") => None,
        DataType::Float64 => Some("Float64 is allowed only for research `*_f64` columns"),
        DataType::Timestamp(_, None) => Some("Timestamp without timezone"),
        DataType::Timestamp(_, Some(_)) => Some("Timestamp unit other than microseconds"),
        DataType::LargeUtf8 | DataType::LargeBinary => Some("64-bit offset (Large*) type"),
        DataType::Utf8View | DataType::BinaryView => {
            Some("view type (cast Polars string_view to Utf8)")
        }
        DataType::Float16 | DataType::Float32 => Some("Float16/Float32"),
        DataType::Date32 | DataType::Date64 => Some("Date"),
        DataType::Duration(_) => Some("Duration (use Int64 `*_us`)"),
        DataType::Map(_, _) => Some("Map"),
        DataType::Union(_, _) => Some("Union"),
        DataType::List(_)
        | DataType::LargeList(_)
        | DataType::FixedSizeList(_, _)
        | DataType::ListView(_)
        | DataType::LargeListView(_) => Some("List in the lake"),
        DataType::Struct(_) => Some("Struct in the lake"),
        DataType::Dictionary(_, _) => Some("Dictionary"),
        DataType::FixedSizeBinary(_) => Some("FixedSizeBinary width other than 32"),
        DataType::Decimal128(_, _) => Some("Decimal128 other than (38, 8)"),
        _ => Some("outside the allow-list"),
    }
}

/// Refuses an Arrow type outside the ARCHITECTURE.md §10-5 allow-list (Int8/16/32/64, Boolean,
/// Utf8, Binary, FixedSizeBinary(32), Timestamp(µs, "UTC"/"+00:00"), Decimal128(38, 8), Float64 for
/// `*_f64` columns only).
pub fn validate_allowed_arrow_type(
    path: &Path,
    column: &str,
    data_type: &DataType,
) -> Result<(), LakeError> {
    if let Some(reason) = find_forbidden_reason(column, data_type) {
        return Err(LakeError::ForbiddenArrowType {
            path: path.to_path_buf(),
            column: column.to_string(),
            data_type: data_type.to_string(),
            reason: reason.to_string(),
        });
    }
    if let DataType::Timestamp(_, Some(tz)) = data_type {
        normalize_tz(tz).map_err(|_| LakeError::UnsupportedTimezone {
            path: path.to_path_buf(),
            column: column.to_string(),
            tz: tz.to_string(),
        })?;
    }
    Ok(())
}

/// Strict comparison of a staged Arrow IPC schema or a lake Parquet file schema (`path`) with the
/// lake schema: same column names in the same order, allowed types only, each type equal (a time
/// column: Timestamp(µs) with zone "UTC" or "+00:00", normalized to "UTC" when decoded; Int64 or
/// any other type refused), same nullability. Schema and field metadata are not compared.
pub fn validate_lake_arrow_schema(
    schema: &LakeSchema,
    actual: &Schema,
    path: &Path,
) -> Result<(), LakeError> {
    let mismatch = |reason: String| LakeError::SchemaMismatch {
        path: path.to_path_buf(),
        schema: schema.schema_id().to_string(),
        reason,
    };
    for (index, field) in actual.fields().iter().enumerate() {
        validate_allowed_arrow_type(path, field.name(), field.data_type())?;
        let Some(expected) = schema.arrow_schema.fields().get(index) else {
            return Err(mismatch(format!("unexpected column `{}`", field.name())));
        };
        if field.name() != expected.name() {
            return Err(mismatch(format!(
                "column {index} is `{}`, expected `{}`",
                field.name(),
                expected.name()
            )));
        }
        validate_column_type(path, field, expected, schema)?;
        if field.is_nullable() != expected.is_nullable() {
            return Err(mismatch(format!(
                "column `{}` nullable={}, expected nullable={}",
                field.name(),
                field.is_nullable(),
                expected.is_nullable()
            )));
        }
    }
    if actual.fields().len() != schema.arrow_schema.fields().len() {
        let missing: Vec<&str> = schema.arrow_schema.fields()[actual.fields().len()..]
            .iter()
            .map(|f| f.name().as_str())
            .collect();
        return Err(mismatch(format!("missing columns {missing:?}")));
    }
    Ok(())
}

/// Column type check after the allow-list. A time column must be Timestamp(µs) (its zone was
/// already checked with `normalize_tz`); an Int64 or any other type is
/// [`LakeError::TimeColumnNotTimestamp`] (C20-09 "Int64 시각 거부"). Other columns: equal type.
fn validate_column_type(
    path: &Path,
    field: &Field,
    expected: &Field,
    schema: &LakeSchema,
) -> Result<(), LakeError> {
    if let DataType::Timestamp(_, _) = expected.data_type() {
        return match field.data_type() {
            DataType::Timestamp(TimeUnit::Microsecond, Some(_)) => Ok(()),
            other => Err(LakeError::TimeColumnNotTimestamp {
                path: path.to_path_buf(),
                column: field.name().clone(),
                data_type: other.to_string(),
            }),
        };
    }
    if field.data_type() != expected.data_type() {
        return Err(LakeError::SchemaMismatch {
            path: path.to_path_buf(),
            schema: schema.schema_id().to_string(),
            reason: format!(
                "column `{}` has type {}, expected {}",
                field.name(),
                field.data_type(),
                expected.data_type()
            ),
        });
    }
    Ok(())
}
