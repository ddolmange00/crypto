use super::*;
use crypto_runtime::decision_tape::{decode_recorder_steps, decode_steps, decode_stored_steps};
use crypto_store::tape::{IngestLease, TapePrefix, build_ingest_lease, physical_row_bytes};

fn lease(first: u64, end_exclusive: u64) -> Fallible<TapeRecord> {
    Ok(build_ingest_lease(
        IngestLease {
            first,
            end_exclusive,
        },
        Ts(MINUTE - 100),
    )?)
}

fn assert_all_recorder_paths_refuse(rows: Vec<TapeRecord>, reason: Option<&str>) -> Fallible<()> {
    let stored = store_rows(rows);
    let range = Some((1, stored.len() as u64));
    let ordinary = decode_recorder_steps(&stored, range)
        .err()
        .ok_or("ordinary recorder decoder accepted invalid lease evidence")?;
    let positioned = decode_positioned_steps(&stored, range, true)
        .err()
        .ok_or("positioned decoder accepted invalid lease evidence")?;
    let mut reader = PositionedTapeReader::new(stored.into_iter().map(Ok), range, true)?;
    let streamed = reader
        .by_ref()
        .collect::<Result<Vec<_>, _>>()
        .err()
        .ok_or("stream decoder accepted invalid lease evidence")?;
    if let Some(reason) = reason {
        for error in [ordinary, positioned, streamed] {
            assert!(error.to_string().contains(reason), "{error}");
        }
    }
    assert!(reader.next().is_none(), "stream refusal must stay latched");
    Ok(())
}

#[test]
fn leases_before_complete_cuts_are_authenticated_in_slice_and_stream_prefixes() -> Fallible<()> {
    let first = build_step(MINUTE, 500)?;
    let second = large_step(2 * MINUTE, 30)?;
    let chunks = encode_step_with_policy(&second, small_chunk_policy())?;
    assert!(chunks.len() > 2);
    let mut rows = vec![
        lease(1, 64)?,
        raw_bar_record(&first)?,
        record(&first)?,
        lease(64, 128)?,
    ];
    rows.extend(chunks);
    let stored = store_rows(rows);
    let end = stored.len() as u64;
    let range = Some((1, end));
    let plain = decode_recorder_steps(&stored, range)?;
    let slice = decode_positioned_steps(&stored, range, true)?;
    let stream = PositionedTapeReader::new(stored.clone().into_iter().map(Ok), range, true)?
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(plain.len(), 2);
    assert_eq!(slice.len(), 2);
    assert_eq!(stream.len(), 2);
    assert_eq!(slice[0].step.batch, first.batch);
    assert_eq!(slice[1].step.batch, second.batch);
    assert_eq!(slice[0].position.first_seq, 3);
    assert_eq!(slice[1].position.first_seq, 5);
    assert_eq!(slice[1].position.last_seq, end);
    for ((actual, expected), unpositioned) in stream.iter().zip(&slice).zip(&plain) {
        assert_eq!(actual.position, expected.position);
        assert_eq!(actual.step.batch, expected.step.batch);
        assert_eq!(actual.step.payloads, expected.step.payloads);
        assert_eq!(unpositioned.batch, expected.step.batch);
        assert_eq!(unpositioned.payloads, expected.step.payloads);
    }
    let mut prefix = TapePrefix::new(1)?;
    for row in &stored {
        prefix.append_canonical(&physical_row_bytes(row.tape_seq, &row.record)?);
        for step in &slice {
            if row.tape_seq == step.position.last_seq {
                assert_eq!(prefix.digest, step.position.prefix_digest);
            }
        }
    }
    // A different valid lease binds different evidence while preserving the same cut bytes.
    let mut changed = stored.clone();
    changed[3].record = lease(64, 129)?;
    let changed = decode_positioned_steps(&changed, range, true)?;
    assert_eq!(
        changed[1].position.content_digest,
        slice[1].position.content_digest
    );
    assert_ne!(
        changed[1].position.prefix_digest,
        slice[1].position.prefix_digest
    );

    // Decision-only readers keep their strict physical input contract.
    let records = stored
        .iter()
        .map(|row| row.record.clone())
        .collect::<Vec<_>>();
    assert!(decode_steps(&records).is_err());
    assert!(decode_stored_steps(&stored, range).is_err());
    assert!(decode_positioned_steps(&stored, range, false).is_err());
    assert!(
        PositionedTapeReader::new(stored.into_iter().map(Ok), range, false)?
            .collect::<Result<Vec<_>, _>>()
            .is_err()
    );
    Ok(())
}

#[test]
fn corrupted_overlapping_and_exhausted_leases_refuse_raw_and_sealed_inputs() -> Fallible<()> {
    let step = build_step(MINUTE, 500)?;
    let mut corrupted = lease(1, 64)?;
    // Keep the original envelope/hash so typed canonical validation sees the mutation.
    corrupted.payload["end_exclusive"] = serde_json::json!(65);
    let mut exhausted_chunks = vec![lease(1, 34)?];
    exhausted_chunks.extend(encode_step_with_policy(
        &large_step(MINUTE, 30)?,
        small_chunk_policy(),
    )?);
    let cases = [
        (vec![corrupted, record(&step)?], "ingest lease"),
        (
            vec![lease(1, 64)?, lease(63, 128)?, record(&step)?],
            "reservations are discontinuous",
        ),
        // The bar's actual ingest sequence is 3; the exclusive end cannot contain it.
        (
            vec![lease(1, 3)?, raw_bar_record(&step)?, record(&step)?],
            "exceeds durable ingest reservation",
        ),
        // The complete cut contains the trade at sequence 4. Outer cut identity is valid.
        (
            vec![lease(1, 4)?, record(&step)?],
            "exceeds durable ingest reservation",
        ),
        (exhausted_chunks, "exceeds durable ingest reservation"),
    ];
    for (rows, reason) in cases {
        assert_all_recorder_paths_refuse(rows, Some(reason))?;
    }
    Ok(())
}

#[test]
fn valid_lease_cannot_interrupt_a_chunked_cut() -> Fallible<()> {
    let step = large_step(MINUTE, 30)?;
    let mut chunks = encode_step_with_policy(&step, small_chunk_policy())?;
    assert!(chunks.len() > 2);
    // This adjacent reservation is canonical and would be valid between complete cuts.
    chunks.insert(1, lease(64, 128)?);
    chunks.insert(0, lease(1, 64)?);
    // Slice decoders refuse this as an invalid native chunk schema; the stream decoder
    // refuses the non-chunk physical row before reconstruction. Both must latch/refuse.
    assert_all_recorder_paths_refuse(chunks, None)
}
