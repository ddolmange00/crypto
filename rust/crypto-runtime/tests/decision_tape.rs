//! Exact decision-cut codec counterexamples; no runtime, durable writer or operational store.
use std::collections::BTreeSet;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{EventId, canonical_digest};
use crypto_domain::num::{Px, Qty, Ts, Vol};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::decision_tape::{
    DECISION_CHUNK_VERSION, DECISION_CONTENT_TAG, DECISION_CUT_ID_TAG, DECISION_CUT_VERSION,
    DECISION_SEAL_VERSION, DecisionTapePolicy, decode_recorder_steps, decode_steps,
    decode_steps_with_policy, decode_stored_steps, encode_step, encode_step_with_policy,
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

#[test]
fn recorder_selection_preserves_full_range_and_rejects_unknown_rows() -> Fallible<()> {
    let first = build_step(MINUTE, 500)?;
    let second = build_step(2 * MINUTE, 500)?;
    let stored = store_rows(vec![
        raw_bar_record(&first)?,
        record(&first)?,
        raw_bar_record(&second)?,
        record(&second)?,
    ]);
    let decoded = decode_recorder_steps(&stored, Some((1, 4)))?;
    assert_eq!(decoded.len(), 2);
    assert_eq!(decoded[0].batch, first.batch);
    assert_eq!(decoded[1].payloads, second.payloads);
    assert!(decode_stored_steps(&stored, Some((1, 4))).is_err());
    assert!(decode_recorder_steps(&stored[1..], Some((1, 4))).is_err());
    assert!(
        decode_recorder_steps(
            &[stored[0].clone(), stored[2].clone(), stored[3].clone()],
            Some((1, 3))
        )
        .is_err()
    );
    for mode in 0..3 {
        let mut damaged = stored.clone();
        match mode {
            0 => {
                damaged[1].record.payload["version"] =
                    serde_json::json!("crypto.v3.DecisionCut.v999")
            }
            1 => {
                damaged[0].record.envelope.stream =
                    crypto_domain::envelope::StreamId::from_registry("R11").ok_or("R11")?
            }
            _ => damaged[0].record.payload["kind"] = serde_json::json!("UNKNOWN_CAPTURE"),
        }
        assert!(decode_recorder_steps(&damaged, Some((1, 4))).is_err());
    }
    assert!(decode_recorder_steps(&[], None)?.is_empty());
    Ok(())
}

#[test]
fn recorder_selection_cannot_hide_capture_interleaved_into_chunked_cut() -> Fallible<()> {
    let step = large_step(MINUTE, 30)?;
    let chunks = encode_step_with_policy(&step, small_chunk_policy())?;
    assert!(chunks.len() > 2);
    let raw = raw_bar_record(&build_step(MINUTE, 500)?)?;
    let mut correct = vec![raw.clone()];
    correct.extend(chunks.clone());
    correct.push(raw.clone());
    let end = correct.len() as u64;
    assert_eq!(
        decode_recorder_steps(&store_rows(correct), Some((1, end)))?[0].payloads,
        step.payloads
    );
    let mut interleaved = chunks;
    interleaved.insert(1, raw);
    let end = interleaved.len() as u64;
    assert!(decode_recorder_steps(&store_rows(interleaved), Some((1, end))).is_err());
    Ok(())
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
    Ok(TapeStep {
        batch,
        payloads,
        execution: None,
    })
}

fn record(step: &TapeStep) -> Fallible<TapeRecord> {
    encode_step(step)?
        .into_iter()
        .next()
        .ok_or_else(|| "missing encoded cut".into())
}

/// Malformed cuts must fail semantic checks even if their outer digest is self-consistent.
fn reseal(record: &mut TapeRecord) -> Fallible<()> {
    let version = record.payload["version"].as_str().ok_or("record version")?;
    record.envelope.payload_hash = canonical_digest(version, &record.payload)?;
    record.envelope.event_id = EventId(canonical_digest(
        DECISION_CUT_ID_TAG,
        &(
            record.envelope.venue,
            record.envelope.available_at,
            record.envelope.payload_hash,
        ),
    )?);
    Ok(())
}

#[test]
fn delayed_barrier_and_all_consumed_metadata_roundtrip_exactly() -> Fallible<()> {
    let step = build_step(MINUTE, 500)?;
    let encoded = encode_step(&step)?;
    assert_eq!(encoded.len(), 1);
    let decoded = decode_steps(&encoded)?;
    assert_eq!(decoded.len(), 1);
    assert_eq!(decoded[0].batch, step.batch);
    assert_eq!(decoded[0].payloads, step.payloads);
    assert_eq!(encode_step(&decoded[0])?, encoded);
    Ok(())
}

#[test]
fn empty_event_cut_keeps_missing_symbols_and_closed_at() -> Fallible<()> {
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: Ts(MINUTE + 9),
        boundary: Ts(MINUTE),
        events: Vec::new(),
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary: Ts(MINUTE),
            present_mask: BTreeSet::new(),
            closed_at: Ts(MINUTE + 9),
        })?,
    })?;
    let step = TapeStep {
        execution: None,
        batch,
        payloads: StepPayloads::new(),
    };
    assert_eq!(decode_steps(&encode_step(&step)?)?[0].batch, step.batch);
    Ok(())
}

#[test]
fn changed_payload_key_envelope_and_barrier_fail_digest_verification() -> Fallible<()> {
    let original = record(&build_step(MINUTE, 500)?)?;
    let mut body = original.clone();
    body.payload["bodies"][0]["body"]["BOOK"]["update_id"] = serde_json::json!(402);
    assert!(decode_steps(&[body]).is_err());
    let mut barrier = original.clone();
    barrier.payload["batch"]["barrier"]["present_mask"] = serde_json::json!([]);
    assert!(decode_steps(&[barrier]).is_err());
    let mut envelope = original.clone();
    envelope.envelope.source_revision = 2;
    assert!(decode_steps(&[envelope]).is_err());
    let mut key = original;
    key.key.class_rank = 4;
    assert!(decode_steps(&[key]).is_err());
    Ok(())
}

#[test]
fn cut_refuses_missing_extra_duplicate_and_reordered_bodies() -> Fallible<()> {
    let original = record(&build_step(MINUTE, 500)?)?;
    for mode in 0..4 {
        let mut cut = original.clone();
        let bodies = cut.payload["bodies"]
            .as_array_mut()
            .ok_or("missing bodies")?;
        match mode {
            0 => {
                bodies.pop();
            }
            1 => bodies.push(bodies[0].clone()),
            2 => bodies[1] = bodies[0].clone(),
            _ => bodies.swap(0, 1),
        }
        reseal(&mut cut)?;
        assert!(decode_steps(&[cut]).is_err());
    }
    let mut missing = build_step(MINUTE, 500)?;
    let event_id = missing.batch.events[0].event_id;
    missing.payloads.remove(&event_id);
    assert!(encode_step(&missing).is_err());
    let mut extra = build_step(MINUTE, 500)?;
    let another = build_step(2 * MINUTE, 500)?;
    let (event_id, body) = another.payloads.into_iter().next().ok_or("fixture body")?;
    extra.payloads.insert(event_id, body);
    assert!(encode_step(&extra).is_err());
    Ok(())
}

#[test]
fn record_order_and_stored_range_detect_removed_complete_cuts() -> Fallible<()> {
    let records = [MINUTE, 2 * MINUTE, 3 * MINUTE]
        .into_iter()
        .map(|at| record(&build_step(at, 500)?))
        .collect::<Fallible<Vec<_>>>()?;
    assert!(decode_steps(&[records[1].clone(), records[0].clone()]).is_err());
    assert!(decode_steps(&[records[0].clone(), records[0].clone()]).is_err());
    let stored: Vec<_> = records
        .into_iter()
        .enumerate()
        .map(|(index, record)| StoredTapeRecord {
            tape_seq: index as u64 + 10,
            record,
        })
        .collect();
    assert_eq!(decode_stored_steps(&stored, Some((10, 12)))?.len(), 3);
    assert!(decode_stored_steps(&stored[1..], Some((10, 12))).is_err());
    assert!(decode_stored_steps(&stored[..2], Some((10, 12))).is_err());
    assert!(decode_stored_steps(&[stored[0].clone(), stored[2].clone()], Some((10, 11))).is_err());
    Ok(())
}

#[test]
fn non_pit_market_receipt_is_refused_even_with_matching_body_digest() -> Fallible<()> {
    let mut step = build_step(MINUTE, 500)?;
    let id = step.batch.events[0].event_id;
    if let Some(EventPayload::Book(book)) = step.payloads.get_mut(&id) {
        book.received_at = Ts(MINUTE + 501);
    }
    let payload = step.payloads.remove(&id).ok_or("fixture book body")?;
    let mut fields = step.batch.into_fields();
    fields.events[0] = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol: Some(Symbol::BTC),
            source_event_time: None,
            available_at: Ts(MINUTE + 500),
            ingest_seq: Some(1),
            provenance: Provenance::ADirect,
        },
        &payload,
    )?;
    step.payloads.insert(fields.events[0].event_id, payload);
    step.batch = StepBatch::try_from(fields)?;
    assert!(encode_step(&step).is_err());
    // Source identity is also checked when the existing digest matches.
    let mut step = build_step(MINUTE, 500)?;
    let mut fields = step.batch.into_fields();
    fields.events[0].received_at = Ts(MINUTE + 499);
    step.batch = StepBatch::try_from(fields)?;
    assert!(encode_step(&step).is_err());
    Ok(())
}

#[test]
fn full_record_bound_includes_outer_envelope_and_never_truncates() -> Fallible<()> {
    let step = build_step(MINUTE, 500)?;
    assert!(
        encode_step_with_policy(
            &step,
            DecisionTapePolicy {
                max_record_bytes: 1,
                max_records_per_cut: 1,
                max_cut_bytes: 1,
            }
        )
        .is_err()
    );
    let cut = record(&step)?;
    let bytes = crypto_domain::canonical::encode_canonical(&serde_json::json!({
        "envelope": cut.envelope, "payload": cut.payload,
    }))?;
    assert!(
        encode_step_with_policy(
            &step,
            DecisionTapePolicy {
                max_record_bytes: bytes.len() - 1,
                max_records_per_cut: 1,
                max_cut_bytes: bytes.len() - 1,
            }
        )
        .is_err()
    );
    assert_eq!(
        encode_step_with_policy(
            &step,
            DecisionTapePolicy {
                max_record_bytes: bytes.len(),
                max_records_per_cut: 1,
                max_cut_bytes: bytes.len(),
            }
        )?,
        vec![cut]
    );
    Ok(())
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

fn wire_bytes(record: &TapeRecord) -> Fallible<usize> {
    Ok(
        crypto_domain::canonical::encode_canonical(&serde_json::json!({
            "envelope": record.envelope, "payload": record.payload,
        }))?
        .len(),
    )
}

#[test]
fn small_cut_retains_the_original_v1_wire_payload_and_envelope() -> Fallible<()> {
    let step = build_step(MINUTE, 500)?;
    let encoded = encode_step(&step)?;
    let bodies = step
        .batch
        .events
        .iter()
        .map(|envelope| {
            let body = step
                .payloads
                .get(&envelope.event_id)
                .ok_or("fixture body")?;
            Ok(serde_json::json!({"event_id": envelope.event_id, "body": body}))
        })
        .collect::<Fallible<Vec<_>>>()?;
    let payload = serde_json::json!({ "version": DECISION_CUT_VERSION,
        "batch": step.batch, "bodies": bodies });
    let cut = encoded.first().ok_or("v1 record")?;
    assert_eq!(encoded.len(), 1);
    assert_eq!(cut.payload, payload);
    let digest = canonical_digest(DECISION_CUT_VERSION, &payload)?;
    assert_eq!(cut.envelope.payload_hash, digest);
    assert_eq!(
        cut.envelope.event_id,
        EventId(canonical_digest(
            DECISION_CUT_ID_TAG,
            &(Venue::BinanceUm, step.batch.decision_at, digest)
        )?)
    );
    Ok(())
}

#[test]
fn large_cut_roundtrips_exact_order_with_bounded_records_and_final_seal() -> Fallible<()> {
    let step = large_step(MINUTE, 180)?;
    let records = encode_step(&step)?;
    assert!(records.len() > 2);
    assert_eq!(records[0].payload["version"], DECISION_CHUNK_VERSION);
    let seal = records.last().ok_or("final seal")?;
    assert_eq!(seal.payload["version"], DECISION_SEAL_VERSION);
    assert_eq!(seal.payload["total_events"], step.batch.events.len());
    assert_eq!(seal.payload["total_chunks"], records.len() - 1);
    let policy = DecisionTapePolicy::default();
    let mut total = 0;
    for record in &records {
        let bytes = wire_bytes(record)?;
        assert!(bytes <= policy.max_record_bytes);
        total += bytes;
    }
    assert!(total <= policy.max_cut_bytes);
    assert!(records.len() <= policy.max_records_per_cut);
    let decoded = decode_steps(&records)?;
    assert_eq!(decoded.len(), 1);
    assert_eq!(decoded[0].batch, step.batch);
    assert_eq!(decoded[0].payloads, step.payloads);
    assert_eq!(encode_step(&decoded[0])?, records);
    let stored = records
        .into_iter()
        .enumerate()
        .map(|(index, record)| StoredTapeRecord {
            tape_seq: 10 + index as u64,
            record,
        })
        .collect::<Vec<_>>();
    assert_eq!(
        decode_stored_steps(&stored, Some((10, 9 + stored.len() as u64)))?[0].batch,
        step.batch
    );
    Ok(())
}

#[test]
fn chunked_cut_binds_exact_current_quote_and_refuses_modified_or_future_price() -> Fallible<()> {
    use crypto_runtime::kernel::position_resume::{
        CurrentMark, QuoteExecution, QuoteExecutionKind,
    };
    let mut step = large_step(MINUTE, 30)?;
    step.execution = Some(QuoteExecution {
        kind: QuoteExecutionKind::Analysis,
        marks: vec![CurrentMark {
            symbol: Symbol::BTC,
            price: Px(95),
            source_at: Ts(MINUTE + 499),
            basis: crypto_shadow::protection::JudgeBasis::MarkWs,
        }],
        trades: Vec::new(),
    });
    let policy = small_chunk_policy();
    let records = encode_step_with_policy(&step, policy)?;
    assert!(records.len() > 2);
    let decoded = decode_steps_with_policy(&records, policy)?;
    assert_eq!(encode_step_with_policy(&decoded[0], policy)?, records);
    let mut modified = records.clone();
    let seal = modified.last_mut().ok_or("quote seal")?;
    seal.payload["execution"]["marks"][0]["price"] = serde_json::json!(96);
    reseal(seal)?;
    assert!(
        decode_steps_with_policy(&modified, policy).is_err(),
        "quote is bound to original chunk digest"
    );
    step.execution.as_mut().ok_or("quotes")?.marks[0].source_at = Ts(MINUTE + 501);
    assert!(encode_step_with_policy(&step, policy).is_err());
    Ok(())
}

#[test]
fn incomplete_duplicate_reordered_and_mixed_chunks_are_atomic_refusals() -> Fallible<()> {
    let policy = small_chunk_policy();
    let records = encode_step_with_policy(&large_step(MINUTE, 24)?, policy)?;
    let other = encode_step_with_policy(&large_step(2 * MINUTE, 24)?, policy)?;
    assert!(records.len() > 3);
    // Every omitted record (first/interior/final seal) refuses the entire cut.
    for index in 0..records.len() {
        let mut missing = records.clone();
        missing.remove(index);
        assert!(decode_steps_with_policy(&missing, policy).is_err());
    }
    let mut duplicate = records.clone();
    duplicate.insert(1, duplicate[0].clone());
    assert!(decode_steps_with_policy(&duplicate, policy).is_err());
    let mut reordered = records.clone();
    reordered.swap(0, 1);
    assert!(decode_steps_with_policy(&reordered, policy).is_err());
    let mut mixed = records.clone();
    mixed[1] = other[1].clone();
    assert!(decode_steps_with_policy(&mixed, policy).is_err());
    // A completed earlier cut cannot make an incomplete trailing cut a partial success.
    let mut prefix = vec![record(&build_step(0, 500)?)?];
    prefix.extend_from_slice(&records[..records.len() - 1]);
    assert!(decode_steps_with_policy(&prefix, policy).is_err());
    let mut wrong_count = records;
    let seal = wrong_count.last_mut().ok_or("seal")?;
    seal.payload["total_events"] = serde_json::json!(1);
    reseal(seal)?;
    assert!(decode_steps_with_policy(&wrong_count, policy).is_err());
    Ok(())
}

/// Deliberately recalculate every chunk/seal digest after tampering: semantic validation must
/// reject the resulting self-consistent wire encoding, independently of hash mismatch.
fn reseal_cut(records: &mut [TapeRecord]) -> Fallible<()> {
    let seal = records.last().ok_or("seal")?;
    let barrier = seal.payload["barrier"].clone();
    let mut pairs = Vec::new();
    for record in &records[..records.len() - 1] {
        pairs.extend(
            record.payload["events"]
                .as_array()
                .ok_or("chunk events")?
                .iter()
                .cloned(),
        );
    }
    let digest = canonical_digest(DECISION_CONTENT_TAG, &(barrier, pairs))?;
    for record in records {
        record.payload["cut_digest"] = serde_json::to_value(digest)?;
        reseal(record)?;
    }
    Ok(())
}

#[test]
fn fully_resealed_multi_record_cut_still_refuses_semantic_pit_violation() -> Fallible<()> {
    let policy = small_chunk_policy();
    let mut records = encode_step_with_policy(&large_step(MINUTE, 24)?, policy)?;
    let pair = &mut records[0].payload["events"][0];
    // Envelope times do not participate in the existing event id; all wire hashes are renewed.
    // Receipt after availability is nevertheless prohibited by the semantic event contract.
    pair["envelope"]["received_at"] = serde_json::to_value(Ts(MINUTE + 501))?;
    reseal_cut(&mut records)?;
    assert!(decode_steps_with_policy(&records, policy).is_err());
    let mut duplicate = encode_step_with_policy(&large_step(MINUTE, 24)?, policy)?;
    let events = duplicate[0].payload["events"]
        .as_array_mut()
        .ok_or("chunk events")?;
    assert!(events.len() > 1);
    events[1] = events[0].clone();
    reseal_cut(&mut duplicate)?;
    assert!(decode_steps_with_policy(&duplicate, policy).is_err());
    Ok(())
}

#[test]
fn cut_record_and_total_byte_limits_refuse_without_truncation() -> Fallible<()> {
    let step = large_step(MINUTE, 24)?;
    let policy = small_chunk_policy();
    let records = encode_step_with_policy(&step, policy)?;
    let total = records
        .iter()
        .map(wire_bytes)
        .collect::<Fallible<Vec<_>>>()?
        .into_iter()
        .sum::<usize>();
    let byte_bound = DecisionTapePolicy {
        max_cut_bytes: total - 1,
        ..policy
    };
    assert!(encode_step_with_policy(&step, byte_bound).is_err());
    assert!(decode_steps_with_policy(&records, byte_bound).is_err());
    let record_bound = DecisionTapePolicy {
        max_records_per_cut: records.len() - 1,
        max_cut_bytes: policy.max_record_bytes * (records.len() - 1),
        ..policy
    };
    assert!(encode_step_with_policy(&step, record_bound).is_err());
    assert!(decode_steps_with_policy(&records, record_bound).is_err());
    let exact = DecisionTapePolicy {
        max_cut_bytes: total,
        max_records_per_cut: records.len(),
        ..policy
    };
    assert_eq!(encode_step_with_policy(&step, exact)?, records);
    assert_eq!(
        decode_steps_with_policy(&records, exact)?[0].batch,
        step.batch
    );
    // One indivisible typed body cannot be silently split or dropped.
    let mut oversized = build_step(MINUTE, 500)?;
    let id = oversized.batch.events[0].event_id;
    let body = oversized.payloads.get_mut(&id).ok_or("book body")?;
    if let EventPayload::Book(book) = body {
        book.book.bids.resize(
            4096,
            BookLevel {
                px: Px(100),
                qty: Qty(30),
            },
        );
    }
    let error = encode_step_with_policy(&oversized, policy)
        .err()
        .ok_or("oversized body accepted")?;
    assert!(error.to_string().contains("serialization byte limit"));
    let mut poisoned = records;
    poisoned[0].payload["oversized"] = serde_json::json!("x".repeat(policy.max_record_bytes));
    let error = decode_steps_with_policy(&poisoned, policy)
        .err()
        .ok_or("oversized record accepted")?;
    assert!(error.to_string().contains("serialization byte limit"));
    Ok(())
}
