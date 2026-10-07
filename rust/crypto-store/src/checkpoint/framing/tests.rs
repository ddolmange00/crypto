//! Direct preflight tests: forged input never reaches StreamReader.
use super::*;
use arrow::datatypes::Schema;
use std::collections::HashMap;
use std::sync::Arc;

fn limits() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 1 << 20,
        max_frame_bytes: 1 << 18,
        max_frame_uncompressed_bytes: 1 << 16,
        max_tokens: 1000,
        max_text_bytes: 1 << 16,
        max_scalar_bytes: 1024,
        max_depth: 32,
        frame_rows: 64,
        frame_text_bytes: 4096,
    }
}

fn frame(compressed: bool) -> Result<Vec<u8>> {
    let mut columns = Columns::default();
    columns.push(Token::SeqStart(Some(3)));
    columns.push(Token::Text(
        "compressible compressible compressible compressible",
    ));
    columns.push(Token::I64(-7));
    columns.push(Token::U128(u128::MAX));
    columns.push(Token::SeqEnd);
    let batch = columns.finish()?;
    let options = IpcWriteOptions::default()
        .try_with_compression(compressed.then_some(CompressionType::ZSTD))?;
    let mut writer = StreamWriter::try_new_with_options(Vec::new(), &columns::SCHEMA, options)?;
    writer.write(&batch)?;
    Ok(writer.into_inner()?)
}

// The writer emits schema then batch. Return verified batch metadata/body offsets.
fn batch_offsets(bytes: &[u8]) -> Result<(usize, usize)> {
    let length = |at: usize| -> Result<usize> {
        let raw = bytes
            .get(at + 4..at + 8)
            .ok_or_else(|| invalid("test prefix missing"))?;
        Ok(u32::from_le_bytes(raw.try_into().map_err(|_| invalid("test prefix"))?) as usize)
    };
    let schema_end = 8 + length(0)?;
    let schema = root_as_message(&bytes[8..schema_end]).map_err(|e| invalid(&e.to_string()))?;
    let batch_prefix =
        schema_end + usize::try_from(schema.bodyLength()).map_err(|_| invalid("test body"))?;
    let metadata_start = batch_prefix + 8;
    Ok((metadata_start, metadata_start + length(batch_prefix)?))
}

fn relative(bytes: &[u8], borrowed: &[u8]) -> Result<usize> {
    (borrowed.as_ptr() as usize)
        .checked_sub(bytes.as_ptr() as usize)
        .ok_or_else(|| invalid("test slice outside frame"))
}

fn assert_format(result: Result<()>, expected: &str) {
    match result {
        Err(CheckpointError::Format(reason)) => assert_eq!(reason, expected),
        other => panic!("expected format refusal {expected:?}, got {other:?}"),
    }
}

#[test]
fn valid_compressed_frame_passes_preflight_and_arrow() -> Result<()> {
    let bytes = frame(true)?;
    let schema_len = u32::from_le_bytes(
        bytes[4..8]
            .try_into()
            .map_err(|_| invalid("test schema prefix"))?,
    ) as usize;
    let message =
        root_as_message(&bytes[8..8 + schema_len]).map_err(|e| invalid(&e.to_string()))?;
    assert!(
        message
            .header_as_schema()
            .ok_or_else(|| invalid("test schema"))?
            .features()
            .is_none_or(|v| v.is_empty())
    );
    preflight(&bytes, limits())?;
    let mut reader = StreamReader::try_new(Cursor::new(bytes), None)?;
    assert_eq!(
        reader
            .next()
            .ok_or_else(|| invalid("test batch missing"))??
            .num_rows(),
        5
    );
    assert!(reader.next().is_none());
    Ok(())
}

#[test]
fn schema_and_field_metadata_are_refused_before_owned_map_conversion() -> Result<()> {
    for field_metadata in [false, true] {
        let metadata = HashMap::from([("ignored".to_owned(), "allocation".repeat(100))]);
        let schema = if field_metadata {
            let mut fields = columns::SCHEMA
                .fields()
                .iter()
                .map(|f| f.as_ref().clone())
                .collect::<Vec<_>>();
            fields[0] = fields[0].clone().with_metadata(metadata);
            Schema::new(fields)
        } else {
            columns::SCHEMA.as_ref().clone().with_metadata(metadata)
        };
        let mut columns = Columns::default();
        columns.push(Token::Unit);
        let native = columns.finish()?;
        let batch = RecordBatch::try_new(Arc::new(schema.clone()), native.columns().to_vec())?;
        let options =
            IpcWriteOptions::default().try_with_compression(Some(CompressionType::ZSTD))?;
        let mut writer = StreamWriter::try_new_with_options(Vec::new(), &schema, options)?;
        writer.write(&batch)?;
        let bytes = writer.into_inner()?;
        assert_format(
            preflight(&bytes, limits()),
            if field_metadata {
                "unexpected token field metadata"
            } else {
                "unexpected token schema metadata"
            },
        );
    }
    Ok(())
}

#[test]
fn declared_decompression_bomb_is_refused_without_decoder() -> Result<()> {
    let mut bytes = frame(true)?;
    let (metadata, body) = batch_offsets(&bytes)?;
    let prefix = {
        let message =
            root_as_message(&bytes[metadata..body]).map_err(|e| invalid(&e.to_string()))?;
        let buffers = message
            .header_as_record_batch()
            .and_then(|b| b.buffers())
            .ok_or_else(|| invalid("test buffers"))?;
        let buffer = buffers
            .iter()
            .find(|b| b.length() >= 8)
            .ok_or_else(|| invalid("test compressed buffer"))?;
        body + usize::try_from(buffer.offset()).map_err(|_| invalid("test buffer offset"))?
    };
    bytes[prefix..prefix + 8]
        .copy_from_slice(&(limits().max_frame_uncompressed_bytes as i64 + 1).to_le_bytes());
    assert!(matches!(
        preflight(&bytes, limits()),
        Err(CheckpointError::Limit("frame uncompressed bytes"))
    ));
    Ok(())
}

#[test]
fn eos_requires_exact_terminal_marker() -> Result<()> {
    let bytes = frame(true)?;
    assert_format(
        preflight(&bytes[..bytes.len() - 8], limits()),
        "truncated IPC prefix",
    );
    let mut extra = bytes.clone();
    extra.extend_from_slice(&bytes[bytes.len() - 8..]);
    assert_format(
        preflight(&extra, limits()),
        "IPC end marker/order/trailing bytes",
    );
    let mut wrong = bytes;
    let at = wrong.len() - 8;
    wrong[at] = 0;
    assert_format(
        preflight(&wrong, limits()),
        "IPC continuation marker differs",
    );
    Ok(())
}

#[test]
fn malformed_nodes_overlap_and_uncompressed_batches_are_refused() -> Result<()> {
    let bytes = frame(true)?;
    let (metadata, body) = batch_offsets(&bytes)?;
    let (node_at, buffer_at, first_start) = {
        let message =
            root_as_message(&bytes[metadata..body]).map_err(|e| invalid(&e.to_string()))?;
        let batch = message
            .header_as_record_batch()
            .ok_or_else(|| invalid("test batch metadata"))?;
        let nodes = batch.nodes().ok_or_else(|| invalid("test nodes"))?;
        let buffers = batch.buffers().ok_or_else(|| invalid("test buffers"))?;
        let nonempty = buffers
            .iter()
            .enumerate()
            .filter(|(_, b)| b.length() > 0)
            .collect::<Vec<_>>();
        let (second, _) = nonempty
            .get(1)
            .ok_or_else(|| invalid("test second buffer"))?;
        (
            relative(&bytes, nodes.bytes())?,
            relative(&bytes, buffers.bytes())? + second * 16,
            nonempty[0].1.offset(),
        )
    };
    let mut bad_node = bytes.clone();
    bad_node[node_at..node_at + 8].copy_from_slice(&6i64.to_le_bytes());
    assert_format(preflight(&bad_node, limits()), "token field nodes");
    let mut overlap = bytes;
    overlap[buffer_at..buffer_at + 8].copy_from_slice(&first_start.to_le_bytes());
    assert_format(preflight(&overlap, limits()), "overlapping IPC buffers");
    assert_format(
        preflight(&frame(false)?, limits()),
        "uncompressed token batch",
    );
    Ok(())
}
