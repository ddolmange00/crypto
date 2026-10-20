use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;
use std::sync::Arc;

use arrow::array::{ArrayRef, BooleanArray, Int64Array, StringArray, UInt64Array};
use arrow::datatypes::{DataType, Field, Schema};
use arrow::ipc::writer::FileWriter;
use arrow::record_batch::RecordBatch;
use crypto_domain::readmodel::{ColumnType, columns};
use crypto_surface::{ReaderLimits, ReadmodelReader};

struct Fixture {
    root: PathBuf,
}
impl Fixture {
    fn new(name: &str) -> Result<Self, Box<dyn std::error::Error>> {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../pipeline/scratch/surface-tests")
            .join(format!("{name}-{}", std::process::id()));
        fs::create_dir_all(root.join("campaigns"))?;
        Ok(Self { root })
    }
    fn publish(
        &self,
        generation: u64,
        quantity: &str,
        schema_name: &str,
    ) -> Result<(), Box<dyn std::error::Error>> {
        self.publish_axis("campaigns", generation, quantity, schema_name, None)
    }
    fn publish_axis(
        &self,
        axis: &str,
        generation: u64,
        quantity: &str,
        schema_name: &str,
        column_count: Option<usize>,
    ) -> Result<(), Box<dyn std::error::Error>> {
        let definition = columns(axis).ok_or("missing domain schema")?;
        let definition = &definition[..column_count.unwrap_or(definition.len())];
        fs::create_dir_all(self.root.join(axis))?;
        let fields: Vec<_> = definition
            .iter()
            .map(|column| {
                let dtype = match column.kind {
                    ColumnType::Text => DataType::Utf8,
                    ColumnType::Integer => DataType::Int64,
                    ColumnType::Unsigned => DataType::UInt64,
                    ColumnType::Boolean => DataType::Boolean,
                };
                Field::new(column.name, dtype, column.name != "key")
            })
            .collect();
        let metadata = HashMap::from([
            ("readmodel_schema".to_owned(), schema_name.to_owned()),
            ("readmodel_axis".to_owned(), axis.to_owned()),
            ("generation".to_owned(), generation.to_string()),
            ("as_of_us".to_owned(), "1000000".to_owned()),
            ("state".to_owned(), "READY".to_owned()),
            ("reason_codes".to_owned(), "[]".to_owned()),
            ("policy_fingerprint".to_owned(), "frozen-policy".to_owned()),
            ("ledger_ref".to_owned(), "confirmed:4".to_owned()),
            ("encoding".to_owned(), "typed-columns.v1".to_owned()),
        ]);
        let schema = Arc::new(Schema::new_with_metadata(fields, metadata));
        let arrays: Vec<ArrayRef> = definition
            .iter()
            .map(|column| match column.kind {
                ColumnType::Text => Arc::new(StringArray::from(vec![match column.name {
                    "key" => Some("campaign-a"),
                    "qty_e8" => Some(quantity),
                    "package_version" => Some("0.39.0"),
                    _ => None,
                }])) as ArrayRef,
                ColumnType::Integer => Arc::new(Int64Array::from(vec![None])) as ArrayRef,
                ColumnType::Unsigned => Arc::new(UInt64Array::from(vec![None])) as ArrayRef,
                ColumnType::Boolean => Arc::new(BooleanArray::from(vec![None])) as ArrayRef,
            })
            .collect();
        let batch = RecordBatch::try_new(Arc::clone(&schema), arrays)?;
        let path = self.root.join(axis).join(format!("gen-{generation}.arrow"));
        let mut writer = FileWriter::try_new(fs::File::create(path)?, &schema)?;
        writer.write(&batch)?;
        writer.finish()?;
        Ok(())
    }
}

#[test]
fn original_map_attributes_are_unknown_and_partial_upgrade_is_refused()
-> Result<(), Box<dyn std::error::Error>> {
    let fixture = Fixture::new("original-map")?;
    fixture.publish_axis("map", 1, "1", "readmodel.map.v1", Some(8))?;
    let reader = ReadmodelReader::new(&fixture.root, ReaderLimits::default());
    let original = reader.load("map")?;
    for name in ["grade", "blocking", "relative_position"] {
        assert!(
            original.rows[0]
                .get(name)
                .is_some_and(serde_json::Value::is_null)
        );
    }
    fixture.publish_axis("map", 2, "1", "readmodel.map.v1", None)?;
    assert_eq!(reader.load("map")?.generation, 2);
    fixture.publish_axis("map", 3, "1", "readmodel.map.v1", Some(9))?;
    assert_eq!(
        reader
            .load("map")
            .err()
            .ok_or("partial upgrade accepted")?
            .code,
        "SCHEMA_UNSUPPORTED"
    );
    // A view-only generation from before the trend rows: every appended attribute is null.
    fixture.publish_axis("map", 4, "1", "readmodel.map.v1", Some(11))?;
    let views_only = reader.load("map")?;
    assert_eq!(views_only.generation, 4);
    for column in &columns("map").ok_or("schema")?[11..] {
        assert!(views_only.rows[0][column.name].is_null());
    }
    fixture.publish_axis("map", 5, "1", "readmodel.map.v1", Some(12))?;
    assert_eq!(
        reader
            .load("map")
            .err()
            .ok_or("partial trend upgrade accepted")?
            .code,
        "SCHEMA_UNSUPPORTED"
    );
    Ok(())
}
#[test]
fn original_whynot_has_unknown_candidate_fields_and_partial_upgrade_is_refused()
-> Result<(), Box<dyn std::error::Error>> {
    let fixture = Fixture::new("original-whynot")?;
    fixture.publish_axis("whynot", 1, "1", "readmodel.whynot.v1", Some(22))?;
    let reader = ReadmodelReader::new(&fixture.root, ReaderLimits::default());
    let old = reader.load("whynot")?;
    for column in &columns("whynot").ok_or("schema")?[22..] {
        assert!(old.rows[0][column.name].is_null());
    }
    fixture.publish_axis("whynot", 2, "1", "readmodel.whynot.v1", None)?;
    assert_eq!(reader.load("whynot")?.rows[0]["package_version"], "0.39.0");
    fixture.publish_axis("whynot", 3, "1", "readmodel.whynot.v1", Some(23))?;
    assert_eq!(
        reader
            .load("whynot")
            .err()
            .ok_or("partial upgrade accepted")?
            .code,
        "SCHEMA_UNSUPPORTED"
    );
    Ok(())
}
/// 2026-10-19 generation: the surface deploys first and reads the engine's previous generation
/// (map 35 · cardbook 53 · whynot 45 · capital 28 columns) with the appended columns as null; any
/// other truncation of those axes is still refused.
#[test]
fn previous_generation_of_the_20261019_columns_reads_null_and_partial_upgrade_is_refused()
-> Result<(), Box<dyn std::error::Error>> {
    let fixture = Fixture::new("gen-20261019")?;
    let reader = ReadmodelReader::new(&fixture.root, ReaderLimits::default());
    for (axis, previous) in [
        ("map", 35),
        ("cardbook", 53),
        ("whynot", 45),
        ("capital", 28),
    ] {
        let schema = format!("readmodel.{axis}.v1");
        fixture.publish_axis(axis, 1, "1", &schema, Some(previous))?;
        let old = reader.load(axis)?;
        for column in &columns(axis).ok_or("schema")?[previous..] {
            assert!(old.rows[0][column.name].is_null(), "{axis}.{}", column.name);
        }
        fixture.publish_axis(axis, 2, "1", &schema, None)?;
        assert_eq!(reader.load(axis)?.generation, 2);
        // One column short of the previous generation (map 36 is the whole current schema).
        fixture.publish_axis(axis, 3, "1", &schema, Some(previous - 1))?;
        assert_eq!(
            reader
                .load(axis)
                .err()
                .ok_or("partial upgrade accepted")?
                .code,
            "SCHEMA_UNSUPPORTED"
        );
    }
    Ok(())
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

#[test]
fn typed_projection_preserves_i128_pin_and_delta_provenance()
-> Result<(), Box<dyn std::error::Error>> {
    let fixture = Fixture::new("typed")?;
    fixture.publish(8, "123456789012345678901", "readmodel.campaigns.v1")?;
    let reader = ReadmodelReader::new(&fixture.root, ReaderLimits::default());
    let original = reader.load("campaigns")?;
    assert_eq!(original.rows[0]["qty_e8"], "123456789012345678901");
    fixture.publish(9, "123456789012345678900", "readmodel.campaigns.v1")?;
    let next = reader.load("campaigns")?;
    let delta = crypto_surface::ws::build_delta(&original, &next);
    assert_eq!(delta["base_gen"], 8);
    assert_eq!(delta["gen"], 9);
    assert_eq!(delta["ops"][0]["value"]["package_version"], "0.39.0");
    assert_eq!(delta["ops"][0]["value"]["qty_e8"], "123456789012345678900");
    assert_eq!(delta["ledger_ref"], "confirmed:4");
    Ok(())
}

#[test]
fn newest_invalid_projection_never_falls_back_to_old_or_unsupported_generation()
-> Result<(), Box<dyn std::error::Error>> {
    let fixture = Fixture::new("invalid")?;
    fixture.publish(1, "1", "readmodel.campaigns.v1")?;
    fixture.publish(2, "2", "readmodel.campaigns.v2")?;
    let reader = ReadmodelReader::new(&fixture.root, ReaderLimits::default());
    assert_eq!(
        reader
            .load("campaigns")
            .err()
            .ok_or("invalid projection accepted")?
            .code,
        "SCHEMA_UNSUPPORTED"
    );
    assert_eq!(
        reader
            .load("../campaigns")
            .err()
            .ok_or("path accepted")?
            .code,
        "AXIS_UNSUPPORTED"
    );
    let limited = ReadmodelReader::new(
        &fixture.root,
        ReaderLimits {
            max_file_bytes: 1,
            ..ReaderLimits::default()
        },
    );
    assert_eq!(
        limited
            .load("campaigns")
            .err()
            .ok_or("oversize accepted")?
            .code,
        "DECODE_BUDGET"
    );
    Ok(())
}

#[test]
fn observed_generation_cannot_move_backward() -> Result<(), Box<dyn std::error::Error>> {
    let fixture = Fixture::new("regression")?;
    fixture.publish(1, "1", "readmodel.campaigns.v1")?;
    fixture.publish(2, "2", "readmodel.campaigns.v1")?;
    let reader = ReadmodelReader::new(&fixture.root, ReaderLimits::default());
    assert_eq!(reader.load("campaigns")?.generation, 2);
    fs::remove_file(fixture.root.join("campaigns/gen-2.arrow"))?;
    assert_eq!(
        reader
            .load("campaigns")
            .err()
            .ok_or("regression accepted")?
            .code,
        "GENERATION_REGRESSION"
    );
    let old = reader
        .load("not-registered")
        .err()
        .ok_or("unknown axis accepted")?;
    assert_eq!(old.code, "AXIS_UNSUPPORTED");
    Ok(())
}

async fn request(
    address: std::net::SocketAddr,
    method: &str,
    path: &str,
) -> Result<String, Box<dyn std::error::Error>> {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let mut socket = tokio::net::TcpStream::connect(address).await?;
    socket
        .write_all(
            format!("{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                .as_bytes(),
        )
        .await?;
    let mut wire = Vec::new();
    tokio::time::timeout(
        std::time::Duration::from_secs(5),
        socket.read_to_end(&mut wire),
    )
    .await??;
    Ok(String::from_utf8(wire)?)
}

#[tokio::test]
async fn http_snapshot_keeps_headers_and_rejects_mutation_and_unknown_api()
-> Result<(), Box<dyn std::error::Error>> {
    let fixture = Fixture::new("http")?;
    fixture.publish(1, "123456789012345678901", "readmodel.campaigns.v1")?;
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let address = listener.local_addr()?;
    let router = crypto_surface::build_router(
        ReadmodelReader::new(&fixture.root, ReaderLimits::default()),
        fixture.root.join("dist"),
    );
    let server = tokio::spawn(async move { axum::serve(listener, router).await });
    let snapshot = request(address, "GET", "/api/v1/rm/campaigns?size=1").await?;
    assert!(snapshot.starts_with("HTTP/1.1 200"));
    assert!(snapshot.contains("x-rm-schema: readmodel.campaigns.v1"));
    assert!(snapshot.contains("x-rm-gen: 1"));
    assert!(snapshot.contains("123456789012345678901"));
    assert!(snapshot.contains("0.39.0"));
    assert!(
        request(address, "GET", "/api/v1/rm/campaigns?gen=1")
            .await?
            .starts_with("HTTP/1.1 200")
    );
    fixture.publish(2, "2", "readmodel.campaigns.v1")?;
    let changed = request(address, "GET", "/api/v1/rm/campaigns?gen=1").await?;
    assert!(changed.starts_with("HTTP/1.1 409"));
    assert!(changed.contains("GENERATION_CHANGED"));
    assert!(
        request(address, "POST", "/api/v1/rm/campaigns")
            .await?
            .starts_with("HTTP/1.1 405")
    );
    assert!(
        request(address, "GET", "/api/v1/not-an-axis")
            .await?
            .starts_with("HTTP/1.1 404")
    );
    assert!(
        request(address, "GET", "/api/v1/rm/campaigns?size=201")
            .await?
            .starts_with("HTTP/1.1 400")
    );
    server.abort();
    let _ = server.await;
    Ok(())
}
