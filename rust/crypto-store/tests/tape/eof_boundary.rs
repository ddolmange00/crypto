//! EOF at an actual native append boundary differs from EOF inside its next IPC message.
use super::*;
use arrow::ipc::{MessageHeader, root_as_message};
use crypto_store::tape::TapePrefix;

struct NativeAppendBytes {
    first: Vec<u8>,
    second: Vec<u8>,
    first_records: Vec<(u64, TapeRecord)>,
    all_records: Vec<(u64, TapeRecord)>,
    first_prefix: TapePrefix,
    all_prefix: TapePrefix,
    metadata_end: usize,
}

fn write_native_appends() -> Result<NativeAppendBytes, Box<dyn Error>> {
    let directory = TempDir::new()?;
    let mut writer = open(directory.path())?;
    let first_records = records(H13, 1, 2)?;
    let first_receipt = writer.append(&first_records)?;
    let path = first_receipt
        .segment
        .ok_or("native first segment")?
        .path(directory.path())?;
    // Capture a genuine durable append before any next message or close/EOS is written.
    let first = fs::read(&path)?;
    let next_records = records(H13 + 5_000, 3, 2)?;
    let next_receipt = writer.append(&next_records)?;
    assert_eq!(next_receipt.segment, first_receipt.segment);
    let complete = fs::read(&path)?;
    assert!(complete.starts_with(&first));
    let second = complete[first.len()..].to_vec();
    drop(writer); // The original writer's Drop does not manufacture an EOS marker.

    assert_eq!(second.get(..4), Some([0xff; 4].as_slice()));
    let length = i32::from_le_bytes(
        second
            .get(4..8)
            .ok_or("native message prefix")?
            .try_into()?,
    );
    let metadata_end = 8 + usize::try_from(length)?;
    let message = root_as_message(second.get(8..metadata_end).ok_or("native metadata")?)
        .map_err(|error| format!("native metadata FlatBuffer: {error}"))?;
    assert_eq!(message.header_type(), MessageHeader::RecordBatch);
    let body_length = usize::try_from(message.bodyLength())?;
    assert!(metadata_end > 9 && body_length > 1);
    assert_eq!(metadata_end.checked_add(body_length), Some(second.len()));

    let first_records: Vec<_> = (1..=2).zip(first_records).collect();
    let all_records = first_records
        .iter()
        .cloned()
        .chain((3..=4).zip(next_records))
        .collect();
    Ok(NativeAppendBytes {
        first,
        second,
        first_records,
        all_records,
        first_prefix: first_receipt.prefix,
        all_prefix: next_receipt.prefix,
        metadata_end,
    })
}

fn read_boundary(
    bytes: &[u8],
    expected_records: &[(u64, TapeRecord)],
    expected_prefix: TapePrefix,
) -> Result<SegmentEnd, Box<dyn Error>> {
    let directory = TempDir::new()?;
    let path = SegmentId::hour_of(Ts(H13)).path(directory.path())?;
    fs::create_dir_all(path.parent().ok_or("native day directory")?)?;
    fs::write(&path, bytes)?; // This fixture owns only bytes from the two native test appends.
    let reader = TapeReader::open(directory.path())?;
    let actual_records: Vec<_> = reader
        .records()
        .map(|row| row.map(|row| (row.tape_seq, row.record)))
        .collect::<Result<_, _>>()?;
    assert_eq!(actual_records, expected_records);
    let mut prefix = TapePrefix::new(1)?;
    let summary = reader.scan_with_prefix(Some(&mut prefix))?;
    assert_eq!(
        prefix, expected_prefix,
        "partial append must not alter the complete native prefix"
    );
    assert_eq!(summary.len(), 1);
    assert_eq!(summary[0].records, expected_records.len() as u64);
    assert_eq!(
        summary[0].seqs,
        Some((1, expected_records.last().ok_or("complete native rows")?.0))
    );
    Ok(summary
        .into_iter()
        .next()
        .ok_or("native segment summary")?
        .end)
}

#[test]
fn complete_native_message_eof_without_eos_is_unterminated() -> TestResult {
    let original = write_native_appends()?;
    assert_eq!(
        read_boundary(
            &original.first,
            &original.first_records,
            original.first_prefix
        )?,
        SegmentEnd::Unterminated,
    );
    let complete: Vec<_> = original
        .first
        .iter()
        .chain(&original.second)
        .copied()
        .collect();
    assert_eq!(
        read_boundary(&complete, &original.all_records, original.all_prefix)?,
        SegmentEnd::Unterminated,
    );
    Ok(())
}

fn assert_torn_boundaries(original: &NativeAppendBytes, cases: &[(&str, usize)]) -> TestResult {
    let mut incorrect = Vec::new();
    for &(name, length) in cases {
        let tail = original
            .second
            .get(..length)
            .ok_or("native truncated message extent")?;
        let bytes: Vec<_> = original.first.iter().chain(tail).copied().collect();
        let end = read_boundary(&bytes, &original.first_records, original.first_prefix)?;
        eprintln!(
            "native IPC EOF boundary {name}: tail_bytes={length} complete_seqs=1..2 end={end:?}"
        );
        if !matches!(end, SegmentEnd::TornTail { .. }) {
            incorrect.push((name, length, end));
        }
    }
    assert!(
        incorrect.is_empty(),
        "incomplete original IPC messages are not clean append boundaries: {incorrect:?}"
    );
    Ok(())
}

#[test]
fn partial_native_ipc_prefix_after_complete_rows_is_torn_tail() -> TestResult {
    let original = write_native_appends()?;
    assert_torn_boundaries(
        &original,
        &[
            ("prefix-byte-1", 1),
            ("prefix-byte-2", 2),
            ("prefix-byte-3", 3),
            ("continuation-without-length", 4),
            ("continuation-length-byte-1", 5),
            ("continuation-length-byte-2", 6),
            ("continuation-length-byte-3", 7),
        ],
    )
}

#[test]
fn partial_native_ipc_metadata_or_body_keeps_complete_rows_and_prefix_only() -> TestResult {
    let original = write_native_appends()?;
    assert_torn_boundaries(
        &original,
        &[
            ("metadata-missing", 8),
            ("metadata-partial", 8 + (original.metadata_end - 8) / 2),
            ("metadata-final-byte-missing", original.metadata_end - 1),
            ("body-missing", original.metadata_end),
            (
                "body-partial",
                original.metadata_end + (original.second.len() - original.metadata_end) / 2,
            ),
            ("body-final-byte-missing", original.second.len() - 1),
        ],
    )
}
