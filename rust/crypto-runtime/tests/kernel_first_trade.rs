//! F-1 functional connection gate: real bars/producers, full native fills and pending stages.
//! True partial fills belong to F-2; this does not establish research/economic acceptance (②).
mod first_trade_fixture;
mod kernel_fixture;
use crypto_domain::campaign::LayerKind;
use crypto_domain::capability::CapabilityState;
use crypto_domain::num::Qty;
use crypto_domain::scenario::EntryStage;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::chain::DurableTransition;
use crypto_runtime::decision_tape::{PositionedTapeReader, encode_step};
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::snapshot::artifact::read_kernel_checkpoint;
use crypto_runtime::kernel::{
    Kernel,
    state::{CampaignState, DecisionState},
};
use crypto_store::checkpoint::CheckpointLimits;
use crypto_store::lake::ZoneCap;
use crypto_store::ledger::{LedgerLane, LedgerPolicy, LedgerReader, LockOwner, Watermark, lane_of};
use crypto_store::tape::{TapeOptions, TapePolicy, TapeReader, TapeWriter};
use kernel_fixture::*;
use serde_json::Value;
use std::collections::BTreeSet;

#[test]
fn normal_history_new_trade_keeps_owner_across_swap_and_closes_one_ledger() -> Fallible<()> {
    let config = first_trade_fixture::config()?;
    assert!(config.injections.is_empty());
    assert!(config.recipes.is_empty());
    let (book, eth, bars) = first_trade_fixture::history(6200)?;
    let dir = tempfile::Builder::new().prefix("i43f_first_").tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let tape_root = dir.path().join("tape");
    let mut tape_writer = TapeWriter::open(
        &tape_root,
        TapeOptions {
            owner: LockOwner::current("first-trade-full-file-test"),
            policy: TapePolicy::default(),
            zone: ZoneCap {
                zone: "Z2".into(),
                cap_bytes: 128 << 20,
            },
            sealed_through: 0,
        },
    )?;
    let last = bars.last().ok_or("bars")?[0].close_time()?;
    let mut kernel = Kernel::create(
        &config,
        vec![
            first_trade_fixture::source(&book, last, Symbol::BTC),
            first_trade_fixture::source(&eth, last, Symbol::ETH),
        ],
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    assert!(kernel.state().orders.is_empty() && kernel.state().campaigns.is_empty());
    let mut pending = None;
    let mut stop = None;
    let mut evidence = Vec::new();
    let mut captured = None;
    let mut suffix = Vec::new();
    for (index, bar) in bars.iter().enumerate() {
        let mut step = first_trade_fixture::step(bar)?;
        if index == 0 {
            first_trade_fixture::clear(&mut step)?;
        }
        // Actual capability events suspend increases at the H4 trigger close. Recovery
        // judges both retained triggers in the same common allocation at +4801m.
        if index == 4799 {
            first_trade_fixture::capability(&mut step, CapabilityState::Missing, Symbol::BTC)?;
        }
        if index == 4799 {
            first_trade_fixture::capability(&mut step, CapabilityState::Missing, Symbol::ETH)?;
        }
        if index == 4800 {
            first_trade_fixture::capability(&mut step, CapabilityState::Ready, Symbol::BTC)?;
            first_trade_fixture::capability(&mut step, CapabilityState::Ready, Symbol::ETH)?;
        }
        if index == 4801 {
            first_trade_fixture::swap(
                &mut step,
                &kernel.state().package_registry,
                kernel.state().authority.kill_epoch,
            )?;
        }
        tape_writer.append(&encode_step(&step)?)?;
        let rows = kernel.step(&step.batch, &step.payloads)?;
        if index % 137 == 0 || index % 60 == 59 || (4798..=4804).contains(&index) {
            restore_books(&mut kernel, step.batch.decision_at, index == 4800)?;
        }
        if index == 4800 {
            pending = Some(read_pending_a(kernel.state())?);
            let at = step.batch.decision_at;
            let state = kernel.capture_full_state(at, full_limits().campaign)?;
            // The fixture retains 1,120 days of producer revisions. Size its test import
            // budget from the already captured native entries, without changing any policy.
            let mut restore_limits = full_limits();
            let mut history_entries = 0usize;
            for history in &state.sections().history {
                use crypto_runtime::replay::driver::borrowed_history_snapshot::DriverHistorySnapshot;
                let DriverHistorySnapshot::Borrowed(history) = history else {
                    return Err("expected borrowed first-trade history".into());
                };
                let entries = history
                    .memo
                    .replay
                    .as_ref()
                    .ok_or("native replay")?
                    .allocation_count()
                    .ok_or("history allocation overflow")?;
                eprintln!("{:?} captured replay entries: {entries}", history.symbol);
                history_entries = history_entries
                    .checked_add(entries)
                    .ok_or("history allocation overflow")?;
            }
            restore_limits.owner.max_entries =
                restore_limits.owner.max_entries.max(history_entries);
            let tape_reader = TapeReader::open(&tape_root)?;
            let positioned = PositionedTapeReader::new(
                tape_reader.records(),
                Some((1, tape_writer.next_seq() - 1)),
                false,
            )?;
            let mut last_cut = None;
            let mut completed = 0u64;
            for cut in positioned {
                last_cut = Some(cut?.position);
                completed += 1;
            }
            assert_eq!(completed, index as u64 + 1);
            let write_started = std::time::Instant::now();
            let file = state.write_file(
                dir.path(),
                "native-state",
                completed,
                last_cut.as_ref(),
                file_limits(),
            )?;
            eprintln!(
                "first-trade native full file: {} bytes; write {:?}",
                file.bytes,
                write_started.elapsed()
            );
            kernel.record_checkpoint(file, at)?;
            let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
            captured = Some((reader.verify()?.last_seq, restore_limits));
        }
        if let Some(original) = &pending {
            verify_retained_a(kernel.state(), original, &mut stop)?;
            if index == 4801 {
                verify_swap(kernel.state(), original)?;
            }
            if index == 4802 {
                assert!(
                    !kernel
                        .state()
                        .orders
                        .values()
                        .any(|o| o.campaign_id == original.campaign_id)
                );
            }
        }
        evidence.extend(rows.into_iter().filter(|r| retain_evidence(r, index)));
        if index > 4800 {
            suffix.push((step, *kernel.chain()));
        }
    }
    let original = pending.ok_or("SCOUT fill and pending CONFIRMATION")?;
    verify_competition(&evidence, &original)?;
    verify_lifecycle(&evidence, &original, kernel.state())?;
    verify_ledger(&kernel, &path, &evidence, &original)?;
    let before = kernel.state().build_summary();
    let chain = *kernel.chain();
    let duplicate = first_trade_fixture::step(bars.last().ok_or("bar")?)?;
    assert!(kernel.step(&duplicate.batch, &duplicate.payloads).is_err());
    assert_eq!(kernel.state().build_summary(), before);
    assert_eq!(
        *kernel.chain(),
        chain,
        "duplicate barrier has no duplicate effect"
    );
    // The original completed native run is the reference. Drop it before constructing the
    // restored kernel so only one full reducer instance is resident during suffix execution.
    drop(kernel);
    drop(tape_writer);
    let (seq, restore_limits) = captured.ok_or("full owner cut")?;
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let read_started = std::time::Instant::now();
    let loaded = read_kernel_checkpoint(dir.path(), &reader, seq, config.run_key, file_limits())?;
    eprintln!(
        "first-trade authenticated native full read {:?}",
        read_started.elapsed()
    );
    assert_eq!(loaded.completed_steps(), 4801);
    let captured = loaded.into_captured();
    let mut restored = Kernel::restore_captured_state(
        &config,
        vec![
            first_trade_fixture::source(&book, last, Symbol::BTC),
            first_trade_fixture::source(&eth, last, Symbol::ETH),
        ],
        captured,
        &reader,
        seq,
        restore_limits,
    )?;
    for (step, expected_chain) in suffix {
        restored.step(&step.batch, &step.payloads)?;
        assert_eq!(
            *restored.chain(),
            expected_chain,
            "fresh full-owner continuation at {:?}",
            step.batch.decision_at
        );
    }
    assert_eq!(restored.state().build_summary(), before);
    Ok(())
}

fn full_limits() -> crypto_runtime::kernel::snapshot::KernelSnapshotLimits {
    crypto_runtime::kernel::snapshot::KernelSnapshotLimits {
        owner: crypto_domain::snapshot::SnapshotLimits {
            max_entries: 2_000_000,
            max_string_bytes: 16_000_000,
        },
        campaign: crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits {
            max_entries: 65536,
            max_string_bytes: 65536,
            protection: crypto_shadow::protection::ProtectionSnapshotLimits {
                max_pending_minutes: 65536,
                max_line_history: 65536,
                max_filled_versions: 65536,
            },
        },
    }
}

// Explicit budgets for this synthetic 1,120-day history; not production retention policy.
fn file_limits() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 2 << 30,
        max_frame_bytes: 16 << 20,
        max_frame_uncompressed_bytes: 16 << 20,
        max_tokens: 1_000_000_000,
        max_text_bytes: 4 << 30,
        max_scalar_bytes: 65536,
        max_depth: 128,
        frame_rows: 65536,
        frame_text_bytes: 1 << 20,
    }
}

fn restore_books(
    kernel: &mut Kernel<'_>,
    at: crypto_domain::num::Ts,
    check_atomic: bool,
) -> Fallible<()> {
    let limits = crypto_domain::snapshot::SnapshotLimits {
        max_entries: 65536,
        max_string_bytes: 65536,
    };
    let saved = kernel.capture_books_snapshot(at)?;
    let bytes = serde_json::to_vec(&saved)?;
    let summary = kernel.state().build_summary();
    let chain = *kernel.chain();
    restore_aux(kernel, at, limits, check_atomic)?;
    if check_atomic {
        assert_eq!(saved.books.len(), 2);
        let mut bad = saved.clone();
        bad.books[0].map_revision += 1;
        bad.books[1].config_hash = crypto_domain::ids::Digest32([99; 32]);
        assert!(
            kernel
                .restore_books_snapshot_checked(bad, at, limits)
                .is_err()
        );
        assert_eq!(
            serde_json::to_vec(&kernel.capture_books_snapshot(at)?)?,
            bytes
        );
        let inputs = kernel.capture_input_snapshot(at)?;
        let input_bytes = serde_json::to_vec(&inputs)?;
        let mut bad = inputs.clone();
        bad.symbols[0].market.consumed_through = Some(crypto_domain::num::Ts(0));
        bad.symbols[1].feed.captured_at = crypto_domain::num::Ts(at.0 + 1);
        assert!(
            kernel
                .restore_input_snapshot_checked(bad, at, limits)
                .is_err()
        );
        assert_eq!(
            serde_json::to_vec(&kernel.capture_input_snapshot(at)?)?,
            input_bytes
        );
        kernel.restore_input_snapshot_checked(serde_json::from_slice(&input_bytes)?, at, limits)?;
        assert_eq!(
            serde_json::to_vec(&kernel.capture_input_snapshot(at)?)?,
            input_bytes
        );
    }
    kernel.restore_books_snapshot_checked(serde_json::from_slice(&bytes)?, at, limits)?;
    assert_eq!(
        serde_json::to_vec(&kernel.capture_books_snapshot(at)?)?,
        bytes
    );
    assert_eq!(kernel.state().build_summary(), summary);
    assert_eq!(*kernel.chain(), chain);
    Ok(())
}

fn restore_aux(
    kernel: &mut Kernel<'_>,
    at: crypto_domain::num::Ts,
    limits: crypto_domain::snapshot::SnapshotLimits,
    check_atomic: bool,
) -> Fallible<()> {
    let aux = kernel.capture_aux_snapshot(at)?;
    let wire = serde_json::to_vec(&aux)?;
    if check_atomic {
        assert!(aux.symbols[0].recent.len() == 64);
        assert!(!aux.symbols[0].outcomes.cards.is_empty());
        assert!(!aux.symbols[0].management_providers.is_empty());
        let mut bad = aux.clone();
        bad.symbols[0].counts.steps += 1;
        bad.symbols[1].last_data = None;
        assert!(
            kernel
                .restore_aux_snapshot_checked(bad, at, limits)
                .is_err()
        );
        assert_eq!(
            wire,
            serde_json::to_vec(&kernel.capture_aux_snapshot(at)?)?,
            "later symbol refusal cannot mutate earlier cost/outcome owners"
        );
        let mut bad = aux;
        let records = &mut bad.symbols[0].management_providers[0].records;
        let first = records[0].clone();
        records[1] = first;
        assert!(
            kernel
                .restore_aux_snapshot_checked(bad, at, limits)
                .is_err()
        );
        assert_eq!(wire, serde_json::to_vec(&kernel.capture_aux_snapshot(at)?)?);
    }
    kernel.restore_aux_snapshot_checked(serde_json::from_slice(&wire)?, at, limits)?;
    assert_eq!(wire, serde_json::to_vec(&kernel.capture_aux_snapshot(at)?)?);
    Ok(())
}

fn retain_evidence(row: &DurableTransition, index: usize) -> bool {
    if row.kind != K::PackageEvaluated {
        return matches!(
            row.kind,
            K::ScenarioCreated
                | K::FillObserved
                | K::CampaignClosed
                | K::ShadowOrderCreated
                | K::ShadowOrderCanceled
                | K::ProtectionMoved
                | K::PackageActivation
        );
    }
    match row.payload["schema"].as_str() {
        Some(
            "crypto.v3.package_decision.v1"
            | "crypto.v3.package_entry.v1"
            | "crypto.v3.package_management.v3",
        ) => true,
        Some("crypto.v3.package_readiness.v1") => (4798..=4801).contains(&index),
        _ => false,
    }
}
fn read_pending_a(state: &DecisionState) -> Fallible<CampaignState> {
    let c = state
        .campaigns
        .values()
        .find(|c| c.symbol == Symbol::BTC && c.inventory().0 > 0)
        .ok_or("normal BTC campaign")?;
    assert_eq!(c.pin.package.as_ref().ok_or("owner")?.key.id, "REFERENCE_A");
    assert_eq!(c.stages_filled, BTreeSet::from([EntryStage::Scout]));
    assert!(
        c.thesis.is_some(),
        "actual first-fill thesis supports required management axes"
    );
    let order = state
        .orders
        .values()
        .find(|o| o.campaign_id == c.campaign_id)
        .ok_or("pending stage")?;
    assert_eq!(order.kind, LayerKind::Build(EntryStage::Confirmation));
    assert_eq!(order.order.booked(), Qty(0));
    assert!(order.order.target().0 > 0 && !order.order.is_terminal());
    assert_eq!(order.consumed_fills, 0);
    Ok(c.clone())
}
fn verify_retained_a(
    state: &DecisionState,
    original: &CampaignState,
    stop: &mut Option<crypto_domain::num::Px>,
) -> Fallible<()> {
    if let Some(c) = state.campaigns.get(&original.campaign_id) {
        assert_eq!(
            c.pin, original.pin,
            "activation cannot rebind an existing campaign"
        );
        assert_eq!(c.r0_plan, original.r0_plan);
        if c.inventory().0 > 0 {
            let protection = c.protection.ok_or("held inventory protection")?;
            if let Some(previous) = *stop {
                assert!(
                    protection.realtime_stop.px >= previous,
                    "long SL no-retreat"
                );
            }
            *stop = Some(protection.realtime_stop.px);
            assert!(protection.reduce_only);
            assert!(state.debt.debt(c.campaign_id)?.is_none());
        }
    }
    Ok(())
}
fn verify_swap(state: &DecisionState, original: &CampaignState) -> Fallible<()> {
    assert_eq!(state.package_registry.snapshot().generation, 1);
    assert!(
        state
            .package_registry
            .snapshot()
            .active
            .iter()
            .all(|p| p.key.id == "REFERENCE_B")
    );
    let c = state
        .campaigns
        .get(&original.campaign_id)
        .ok_or("retained inventory")?;
    assert_eq!(c.inventory(), original.inventory());
    assert_eq!(c.stages_filled, original.stages_filled);
    assert!(
        state
            .orders
            .values()
            .filter(|o| o.campaign_id == c.campaign_id)
            .all(
                |o| o.order.state() == crypto_domain::shadow::OrderState::CancelPending
                    && o.order.closing().is_some()
            ),
        "swap requests common cancel; the late-fill window remains owned"
    );
    Ok(())
}

fn readiness_at(rows: &[DurableTransition], minute: i64, id: &str) -> Fallible<Value> {
    rows.iter()
        .find(|r| {
            r.available_at.0 == SYNTH_START + minute * MINUTE
                && r.payload["schema"] == "crypto.v3.package_readiness.v1"
                && r.payload["package"]["key"]["id"] == id
                && r.payload["readiness"]["inputs"]["status"] == "PASSED"
        })
        .map(|r| r.payload.clone())
        .ok_or_else(|| format!("{id} eligible at {minute}").into())
}
fn verify_competition(rows: &[DurableTransition], a: &CampaignState) -> Fallible<()> {
    let winner = readiness_at(rows, 4801, "REFERENCE_A")?;
    let loser = readiness_at(rows, 4801, "REFERENCE_B")?;
    assert_ne!(winner["card_id"], loser["card_id"]);
    for row in [&winner, &loser] {
        let r = &row["readiness"];
        assert_eq!(r["compatibility"]["status"], "PASSED");
        assert_eq!(r["programs"]["status"], "PASSED");
        assert_eq!(r["research"]["judgment"]["status"], "PASSED");
        assert_eq!(r["research"]["lifecycle"], "DRAFT");
        assert_eq!(r["research"]["economic_status"], "UNMEASURED");
        assert_eq!(r["research"]["promoted"], false);
    }
    assert_eq!(winner["readiness"]["approval"]["status"], "PASSED");
    assert!(
        loser["readiness"]["approval"]["reason"]
            .as_str()
            .is_some_and(|v| v.starts_with("ALLOCATION:CapacityRankedOut { rank: 2,")),
        "{loser}"
    );
    assert!(
        rows.iter()
            .any(|r| r.payload["schema"] == "crypto.v3.package_readiness.v1"
                && r.payload["readiness"]["inputs"]["reason"]
                    == "PACKAGE_REQUIRED_CAPABILITY:Ohlcv1m:Missing")
    );
    let a_id = serde_json::to_value(a.card_id)?;
    let a_card = rows
        .iter()
        .find(|r| r.kind == K::ScenarioCreated && r.payload["card_id"] == a_id)
        .ok_or("A creation")?;
    let b_card = rows
        .iter()
        .find(|r| r.kind == K::ScenarioCreated && r.payload["card_id"] == loser["card_id"])
        .ok_or("B creation")?;
    assert_eq!(a_card.payload["variant"], "SB-R");
    assert_eq!(a_card.payload["alignment"], "WITH");
    assert_eq!(b_card.payload["variant"], "SX-A");
    let b_entry = rows
        .iter()
        .find(|r| {
            r.available_at.0 == SYNTH_START + 4801 * MINUTE
                && r.payload["schema"] == "crypto.v3.package_entry.v1"
                && r.payload["card_id"] == loser["card_id"]
        })
        .ok_or("B entry declaration")?;
    assert_eq!(b_entry.payload["stage"], "CONFIRMATION");
    assert_eq!(b_entry.payload["trigger"]["trigger_tf"], "H4");
    assert!(
        rows.iter()
            .any(|r| r.payload["schema"] == "crypto.v3.package_entry.v1"
                && r.payload["card_id"] == winner["card_id"]
                && r.payload["stage"] == "SCOUT"
                && r.payload["trigger"]["trigger_tf"] == "M1")
    );
    Ok(())
}

fn verify_lifecycle(
    rows: &[DurableTransition],
    original: &CampaignState,
    state: &DecisionState,
) -> Fallible<()> {
    let id = serde_json::to_value(original.campaign_id)?;
    let pin = serde_json::to_value(&original.pin.package)?;
    let fills: Vec<_> = rows
        .iter()
        .filter(|r| r.kind == K::FillObserved && r.payload["campaign_id"] == id)
        .collect();
    assert_eq!(
        fills.len(),
        3,
        "one full entry, TP reduction, final runner exit"
    );
    assert_eq!(fills[0].payload["reduce"], false);
    assert_eq!(fills[0].payload["qty_e8"], original.inventory().0);
    let mut remaining = original.inventory().0;
    let mut fees = 0_i128;
    let mut realized = 0_i128;
    let entry = fills[0].payload["px_e8"].as_i64().ok_or("entry")?;
    let mut identities = BTreeSet::new();
    for (i, row) in fills.iter().enumerate() {
        let p = &row.payload;
        assert!(identities.insert(p["intent_hash"].as_str().ok_or("intent")?));
        assert_eq!(p["accounting"]["pin"]["package"], pin);
        assert_eq!(p["arm"], "TRADE_THROUGH");
        fees += p["fee_e16"].as_str().ok_or("fee")?.parse::<i128>()?;
        if i > 0 {
            assert_eq!(p["reduce"], true);
            let qty = p["qty_e8"].as_i64().ok_or("quantity")?;
            remaining -= qty;
            realized +=
                i128::from(p["px_e8"].as_i64().ok_or("exit price")? - entry) * i128::from(qty);
            assert_eq!(p["inventory_after_e8"], remaining);
        }
    }
    assert_eq!(remaining, 0);
    let closed: Vec<_> = rows
        .iter()
        .filter(|r| r.kind == K::CampaignClosed && r.payload["campaign_id"] == id)
        .collect();
    assert_eq!(closed.len(), 1);
    let close = &closed[0].payload;
    assert_eq!(close["exit"], "T1_REJECT_RUNNER");
    assert_eq!(close["package"], pin);
    assert_eq!(
        close["realized_e16"]
            .as_str()
            .ok_or("realized")?
            .parse::<i128>()?,
        realized
    );
    assert_eq!(
        close["fees_e16"].as_str().ok_or("fees")?.parse::<i128>()?,
        fees
    );
    assert_eq!(state.realized_closed.0, realized);
    assert_eq!(state.fees_closed.0, fees);
    assert_eq!(
        close["funding_e16"]
            .as_str()
            .ok_or("funding")?
            .parse::<i128>()?,
        state.funding_closed.0
    );
    assert!(state.funding_closed.0 > 0);
    assert!(state.campaigns.values().all(|c| c.inventory() == Qty(0)));
    assert!(
        rows.iter()
            .any(|r| r.available_at.0 > SYNTH_START + 4802 * MINUTE
                && r.payload["schema"] == "crypto.v3.package_management.v3"
                && r.payload["campaign_id"] == id
                && r.payload["package"] == pin
                && r.payload["recipe"]["recipe_id"] == "A"
                && r.payload["refusal"].is_null())
    );
    assert!(
        rows.iter()
            .any(|r| r.payload["schema"] == "crypto.v3.package_decision.v1"
                && r.payload["assessment"]["package"]["registry_generation"] == 1
                && r.payload["assessment"]["package"]["key"]["id"] == "REFERENCE_B"),
        "new B decisions use the new registry generation"
    );
    Ok(())
}

fn verify_ledger(
    kernel: &Kernel<'_>,
    path: &std::path::Path,
    evidence: &[DurableTransition],
    original: &CampaignState,
) -> Fallible<()> {
    use crypto_runtime::kernel::boundary::AccountingBoundary;
    let reader = LedgerReader::open(path, &LedgerPolicy::default())?;
    let tail = reader.verify()?;
    assert_eq!(tail.chain.head, kernel.chain().head());
    assert_eq!(tail.chain.last_seq, kernel.confirmation().chain_seq);
    assert_eq!(kernel.confirmation().queued_rows, 0);
    assert_eq!(kernel.confirmation().pending_boundaries, 0);
    verify_accounting_boundary(kernel, path)?;
    let mut p1 = 0;
    let mut p2 = 0;
    let mut cas = 0;
    let mut native = Vec::new();
    let mut fills = Vec::new();
    for row in reader.rows_after(0) {
        let row = row?;
        match lane_of(row.kind) {
            LedgerLane::P1 => p1 += 1,
            LedgerLane::P2 => p2 += 1,
            _ => {}
        }
        let payload: Value = if let Some(reference) = row.external_payload() {
            cas += 1;
            assert_eq!(row.kind, K::PackageActivation);
            serde_json::from_slice(&reader.read_external_payload(&reference)?)?
        } else {
            serde_json::from_str(&row.payload)?
        };
        if row.kind == K::PackageActivation {
            assert_eq!(
                payload,
                evidence
                    .iter()
                    .find(|r| r.kind == K::PackageActivation)
                    .ok_or("activation receipt")?
                    .payload
            );
        }
        if row.kind == K::AccountingBoundary {
            let (body, _) = AccountingBoundary::read_at(&reader, row.seq, reader.meta().genesis)?;
            native.extend(
                body.native_consumptions
                    .into_iter()
                    .filter(|n| n.campaign_id == original.campaign_id),
            );
        }
        if row.kind == K::FillObserved {
            fills.push(payload);
        }
    }
    assert!(p1 > 0 && p2 > 0 && cas > 0, "P1={p1}, P2={p2}, CAS={cas}");
    assert_eq!(native.len(), 1);
    assert_eq!(native[0].from, 0);
    assert_eq!(native[0].through, 1);
    assert!(
        native[0].terminal_source_id.is_none(),
        "new native order, no restored source"
    );
    assert_eq!(
        fills,
        evidence
            .iter()
            .filter(|r| r.kind == K::FillObserved)
            .map(|r| r.payload.clone())
            .collect::<Vec<_>>()
    );
    Ok(())
}
