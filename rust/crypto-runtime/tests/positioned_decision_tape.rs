use std::collections::BTreeSet;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::envelope::Provenance;
use crypto_domain::num::{Px, Qty, Ts, Vol};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::decision_tape::{
    DecisionTapePolicy, PositionedTapeReader, decode_positioned_steps, encode_step,
    encode_step_with_policy,
};
use crypto_runtime::kernel::event::{
    BookFact, BookSource, CapabilityFact, EnvelopeFacts, EventPayload, StepPayloads, TradeFact,
    build_envelope,
};
use crypto_runtime::replay::kernel_run::TapeStep;
use crypto_shadow::arms::{BookLevel, BookSnapshot};
use crypto_store::tape::{StoredTapeRecord, TapeRecord};
type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const MINUTE: i64 = 60_000_000;

#[path = "positioned_decision_tape/ingest_lease.rs"]
mod ingest_lease;
#[path = "positioned_decision_tape/minute_admission.rs"]
mod minute_admission;
#[path = "positioned_decision_tape/verified_prefix.rs"]
mod verified_prefix;
#[path = "positioned_decision_tape/worker_lifecycle.rs"]
mod worker_lifecycle;

fn store_rows(rows: Vec<TapeRecord>) -> Vec<StoredTapeRecord> {
    rows.into_iter()
        .enumerate()
        .map(|(index, record)| StoredTapeRecord {
            tape_seq: index as u64 + 1,
            record,
        })
        .collect()
}

fn raw_bar_record(step: &TapeStep) -> Fallible<TapeRecord> {
    let envelope = step
        .batch
        .events
        .iter()
        .find(|event| event.stream.as_str() == "R1")
        .ok_or("missing bar")?
        .clone();
    Ok(TapeRecord {
        key: crypto_domain::envelope::TapeOrderKey::new(
            envelope.available_at,
            crypto_domain::envelope::EventClass::Bar,
            Some(Tf::M1),
            envelope.symbol,
            Some(envelope.venue),
            envelope.venue_seq,
            envelope.ingest_seq,
        ),
        envelope,
        // Only the selector's capture identity is under test here; decoded public frames and
        // complete raw payloads are covered by the real StoreRollupSink session test.
        payload: serde_json::json!({"kind":"KLINE_1M"}),
    })
}

fn build_step(boundary: i64, close_delay: i64) -> Fallible<TapeStep> {
    let receipt = Ts(boundary + close_delay);
    let book = EventPayload::Book(BookFact {
        source: BookSource::L2,
        update_id: 401,
        previous_update_id: Some(400),
        baseline: false,
        sync: CapabilityState::Ready,
        source_event_time: Ts(boundary - 10),
        received_at: receipt,
        book: BookSnapshot {
            bids: vec![
                BookLevel {
                    px: Px(100),
                    qty: Qty(30),
                },
                BookLevel {
                    px: Px(99),
                    qty: Qty(40),
                },
            ],
            asks: vec![
                BookLevel {
                    px: Px(101),
                    qty: Qty(40),
                },
                BookLevel {
                    px: Px(102),
                    qty: Qty(50),
                },
            ],
        },
    });
    let bar = EventPayload::Bar(Bar::try_from(BarFields {
        series_id: SeriesId {
            venue: Venue::BinanceUm,
            symbol: Symbol::BTC,
            origin: SeriesOrigin::Native,
        },
        tf: Tf::M1,
        open_time: Ts(boundary - MINUTE),
        open: Px(100),
        high: Px(102),
        low: Px(99),
        close: Px(101),
        volume: Vol(1000),
        finalized: true,
        bar_source_revision: 0,
        late: false,
    })?);
    let trade = EventPayload::Trade(TradeFact {
        agg_trade_id: 90,
        price: Px(101),
        qty: Qty(2),
        buyer_is_maker: false,
        trade_time: Ts(boundary - 15),
        source_event_time: Ts(boundary - 10),
        received_at: receipt,
        baseline: false,
        sync: CapabilityState::Ready,
    });
    let capability = EventPayload::Capability(CapabilityFact {
        capability: Capability::OrderbookL2,
        state: CapabilityState::Ready,
    });
    // Preserve the exact consumed vector; the kernel applies its deterministic class sorting.
    let mut events = Vec::new();
    let mut payloads = StepPayloads::new();
    for (index, payload) in [book, capability, bar, trade].into_iter().enumerate() {
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(Symbol::BTC),
                source_event_time: None,
                available_at: receipt,
                ingest_seq: Some(index as u64 + 1),
                provenance: Provenance::ADirect,
            },
            &payload,
        )?;
        payloads.insert(envelope.event_id, payload);
        events.push(envelope);
    }
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: receipt,
        boundary: Ts(boundary),
        events,
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary: Ts(boundary),
            present_mask: BTreeSet::from([Symbol::BTC]),
            closed_at: receipt,
        })?,
    })?;
    Ok(TapeStep { batch, payloads, execution: None })
}

fn record(step: &TapeStep) -> Fallible<TapeRecord> {
    encode_step(step)?
        .into_iter()
        .next()
        .ok_or_else(|| "missing encoded cut".into())
}

fn large_step(boundary: i64, trades: usize) -> Fallible<TapeStep> {
    let step = build_step(boundary, 500)?;
    let mut fields = step.batch.into_fields();
    let mut payloads = step.payloads;
    for index in 0..trades {
        let body = EventPayload::Trade(TradeFact {
            agg_trade_id: 1000 + index as u64,
            price: Px(101),
            qty: Qty(2),
            buyer_is_maker: index % 2 == 0,
            trade_time: Ts(boundary - 15),
            source_event_time: Ts(boundary - 10),
            received_at: fields.decision_at,
            baseline: false,
            sync: CapabilityState::Ready,
        });
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(Symbol::BTC),
                source_event_time: None,
                available_at: fields.decision_at,
                ingest_seq: Some(index as u64 + 5),
                provenance: Provenance::ADirect,
            },
            &body,
        )?;
        payloads.insert(envelope.event_id, body);
        fields.events.push(envelope);
    }
    Ok(TapeStep {
        execution: None,
        batch: StepBatch::try_from(fields)?,
        payloads,
    })
}

fn small_chunk_policy() -> DecisionTapePolicy {
    DecisionTapePolicy {
        max_record_bytes: 4096,
        max_records_per_cut: 32,
        max_cut_bytes: 4096 * 32,
    }
}

#[test]
fn exact_positions_include_chunk_seal_and_exclude_between_cut_capture() -> Fallible<()> {
    let first = build_step(MINUTE, 500)?;
    let second = large_step(2 * MINUTE, 30)?;
    let chunks = encode_step_with_policy(&second, small_chunk_policy())?;
    assert!(chunks.len() > 2);
    let raw = raw_bar_record(&first)?;
    let mut rows = vec![raw.clone(), record(&first)?, raw.clone()];
    rows.extend(chunks.clone());
    rows.push(raw.clone());
    let end = rows.len() as u64;
    let stored = store_rows(rows);
    let decoded = decode_positioned_steps(&stored, Some((1, end)), true)?;
    assert_eq!(decoded.len(), 2);
    assert_eq!(decoded[0].position.first_seq, 2);
    assert_eq!(decoded[0].position.last_seq, 2);
    assert_eq!(decoded[1].position.first_seq, 4);
    assert_eq!(decoded[1].position.last_seq, end - 1);
    assert_eq!(decoded[1].position.decision_at, second.batch.decision_at);
    assert_eq!(decoded[0].step.batch, first.batch);
    assert_eq!(decoded[1].step.payloads, second.payloads);
    let isolated =
        decode_positioned_steps(&stored[3..stored.len() - 1], Some((4, end - 1)), false)?;
    assert_eq!(
        isolated[0].position.content_digest,
        decoded[1].position.content_digest
    );
    assert_eq!(
        isolated[0].position.first_seq,
        decoded[1].position.first_seq
    );
    assert_eq!(isolated[0].position.last_seq, decoded[1].position.last_seq);
    assert_eq!(isolated[0].position.prefix_first_seq, 4);
    assert_eq!(decoded[1].position.prefix_first_seq, 1);
    assert_ne!(
        isolated[0].position.prefix_digest,
        decoded[1].position.prefix_digest
    );
    let wire = serde_json::to_vec(&decoded[1].position)?;
    assert_eq!(
        serde_json::from_slice::<crypto_runtime::decision_tape::DecisionTapePosition>(&wire)?,
        decoded[1].position
    );
    assert!(decode_positioned_steps(&stored, Some((1, end)), false).is_err());
    let mut interrupted = chunks;
    interrupted.insert(1, raw);
    let end = interrupted.len() as u64;
    assert!(decode_positioned_steps(&store_rows(interrupted), Some((1, end)), true).is_err());
    Ok(())
}

#[test]
fn missing_reordered_and_mutated_rows_are_refused_and_physical_anchor_changes() -> Fallible<()> {
    let first = build_step(MINUTE, 500)?;
    let second = build_step(2 * MINUTE, 500)?;
    let original = store_rows(vec![record(&first)?, record(&second)?]);
    let decoded = decode_positioned_steps(&original, Some((1, 2)), false)?;
    assert!(decode_positioned_steps(&original[1..], Some((1, 2)), false).is_err());
    let mut reordered = original.clone();
    reordered.swap(0, 1);
    assert!(decode_positioned_steps(&reordered, Some((1, 2)), false).is_err());
    let mut recut = store_rows(vec![record(&second)?, record(&first)?]);
    assert!(decode_positioned_steps(&recut, Some((1, 2)), false).is_err());
    recut[0].record.payload["batch"]["decision_at"] = serde_json::json!(1);
    assert!(decode_positioned_steps(&recut, Some((1, 2)), false).is_err());
    let mut relocated = original.clone();
    for row in &mut relocated {
        row.tape_seq += 10;
    }
    let shifted = decode_positioned_steps(&relocated, Some((11, 12)), false)?;
    assert_eq!(shifted[0].step.batch, decoded[0].step.batch);
    assert_ne!(
        shifted[0].position.content_digest,
        decoded[0].position.content_digest
    );
    // A valid body mutation is reconstructed through native envelope hashes and cut sealing.
    let changed = build_step(MINUTE, 501)?;
    let changed =
        decode_positioned_steps(&store_rows(vec![record(&changed)?]), Some((1, 1)), false)?;
    assert_ne!(
        changed[0].position.content_digest,
        decoded[0].position.content_digest
    );
    assert!(decode_positioned_steps(&[], None, true)?.is_empty());
    Ok(())
}

#[test]
fn streaming_matches_slice_and_latches_incomplete_extra_and_io_failures() -> Fallible<()> {
    let first = build_step(MINUTE, 500)?;
    let second = large_step(2 * MINUTE, 30)?;
    let mut rows = vec![raw_bar_record(&first)?, record(&first)?];
    rows.extend(encode_step_with_policy(&second, small_chunk_policy())?);
    rows.push(raw_bar_record(&second)?);
    let stored = store_rows(rows);
    let end = stored.len() as u64;
    let slice = decode_positioned_steps(&stored, Some((1, end)), true)?;
    let streamed =
        PositionedTapeReader::new(stored.clone().into_iter().map(Ok), Some((1, end)), true)?
            .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(streamed.len(), slice.len());
    for (actual, expected) in streamed.iter().zip(&slice) {
        assert_eq!(actual.position, expected.position);
        assert_eq!(actual.step.batch, expected.step.batch);
        assert_eq!(actual.step.payloads, expected.step.payloads);
    }
    // The remaining expected raw row must be accounted for even after all cuts were yielded.
    let mut missing = PositionedTapeReader::new(
        stored[..stored.len() - 1].iter().cloned().map(Ok),
        Some((1, end)),
        true,
    )?;
    assert!(missing.next().ok_or("first")?.is_ok());
    assert!(missing.next().ok_or("second")?.is_ok());
    assert!(
        missing
            .next()
            .ok_or("missing trailing row refusal")?
            .is_err()
    );
    assert!(missing.next().is_none());
    let mut extra =
        PositionedTapeReader::new(stored.clone().into_iter().map(Ok), Some((1, end - 1)), true)?;
    assert!(extra.next().ok_or("first")?.is_ok());
    assert!(extra.next().ok_or("second")?.is_ok());
    assert!(extra.next().ok_or("extra row refusal")?.is_err());
    assert!(extra.next().is_none());
    let io = crypto_store::tape::TapeError::Io {
        path: "fixture-only".into(),
        source: std::io::Error::other("fixture read interrupted"),
    };
    let input = vec![
        Ok(StoredTapeRecord {
            tape_seq: 1,
            record: record(&first)?,
        }),
        Err(io),
        Ok(StoredTapeRecord {
            tape_seq: 3,
            record: record(&second)?,
        }),
    ];
    let mut interrupted = PositionedTapeReader::new(input.into_iter(), Some((1, 3)), false)?;
    assert!(interrupted.next().ok_or("first")?.is_ok());
    let error = interrupted
        .next()
        .ok_or("IO refusal")?
        .err()
        .ok_or("expected IO error")?;
    assert!(error.to_string().contains("fixture read interrupted"));
    assert!(interrupted.next().is_none());
    let mut gap_rows = stored.clone();
    gap_rows[1].tape_seq += 1;
    let mut gap = PositionedTapeReader::new(gap_rows.into_iter().map(Ok), Some((1, end)), true)?;
    assert!(gap.next().ok_or("physical gap refusal")?.is_err());
    assert!(gap.next().is_none());
    let mut interrupted_chunks = encode_step_with_policy(&second, small_chunk_policy())?;
    interrupted_chunks.insert(1, raw_bar_record(&second)?);
    let interrupted_end = interrupted_chunks.len() as u64;
    let mut raw_inside = PositionedTapeReader::new(
        store_rows(interrupted_chunks).into_iter().map(Ok),
        Some((1, interrupted_end)),
        true,
    )?;
    assert!(
        raw_inside
            .next()
            .ok_or("raw interleaving refusal")?
            .is_err()
    );
    assert!(raw_inside.next().is_none());
    Ok(())
}

#[test]
fn streaming_refuses_oversize_unsealed_cut_before_unbounded_collection() -> Fallible<()> {
    let second = large_step(MINUTE, 30)?;
    let chunks = encode_step_with_policy(&second, small_chunk_policy())?;
    let first_chunk = chunks.first().ok_or("chunk")?.clone();
    let ceiling = DecisionTapePolicy::default().max_records_per_cut;
    // Infinite malicious source proves the reader cannot wait forever for a seal.
    let rows = (1u64..).map(|seq| {
        Ok(StoredTapeRecord {
            tape_seq: seq,
            record: first_chunk.clone(),
        })
    });
    let mut reader = PositionedTapeReader::new(rows, Some((1, u64::MAX)), false)?;
    let error = reader
        .next()
        .ok_or("bounded refusal")?
        .err()
        .ok_or("expected refusal")?;
    assert!(
        error.to_string().contains("max_records_per_cut")
            || error.to_string().contains("max_cut_bytes")
    );
    assert!(reader.next().is_none());
    assert!(ceiling > 0);
    Ok(())
}

#[test]
fn unchanged_final_cut_still_binds_every_prior_cut_and_capture_row() -> Fallible<()> {
    let first = build_step(MINUTE, 500)?;
    let final_step = build_step(2 * MINUTE, 500)?;
    let rows = store_rows(vec![
        record(&first)?,
        raw_bar_record(&first)?,
        record(&final_step)?,
    ]);
    let original = decode_positioned_steps(&rows, Some((1, 3)), true)?;
    for change_capture in [false, true] {
        let mut changed = rows.clone();
        if change_capture {
            // Native capture classification validates metadata; complete raw payload bytes
            // still belong to the authenticated physical prefix.
            changed[1].record.payload["fixture_extra"] = serde_json::json!("changed raw evidence");
        } else {
            changed[0].record = record(&build_step(MINUTE, 501)?)?;
        }
        let decoded = decode_positioned_steps(&changed, Some((1, 3)), true)?;
        assert_eq!(
            decoded[1].position.content_digest,
            original[1].position.content_digest
        );
        assert_ne!(
            decoded[1].position.prefix_digest,
            original[1].position.prefix_digest
        );
        let streamed = PositionedTapeReader::new(changed.into_iter().map(Ok), Some((1, 3)), true)?
            .collect::<Result<Vec<_>, _>>()?;
        assert_eq!(streamed[1].position, decoded[1].position);
    }
    Ok(())
}
