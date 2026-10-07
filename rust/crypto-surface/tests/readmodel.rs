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
        let definition = columns("campaigns").ok_or("missing domain schema")?;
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
            ("readmodel_axis".to_owned(), "campaigns".to_owned()),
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
        let path = self
            .root
            .join("campaigns")
            .join(format!("gen-{generation}.arrow"));
        let mut writer = FileWriter::try_new(fs::File::create(path)?, &schema)?;
        writer.write(&batch)?;
        writer.finish()?;
        Ok(())
    }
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
