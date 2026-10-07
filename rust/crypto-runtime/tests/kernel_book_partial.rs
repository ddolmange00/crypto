//! F-2 acceptance through the normal F-1 readiness path and production isolated SQLite.
mod book_partial_fixture;
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;
use book_partial_fixture as market;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Qty;
use crypto_domain::shadow::FillArm;
use crypto_domain::symbol::Symbol;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::kernel::{Kernel, ledger::WriterSink};
use crypto_runtime::replay::kernel_run::Tape;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use first_trade_fixture as first;
use kernel_fixture::*;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Finish {
    Complete,
    Kill,
    Swap,
    Recover,
    ColdRollback,
}

#[test]
fn new_order_queue_partial_then_completion_in_two_closed_windows() -> Fallible<()> {
    evaluate_lifecycle(Finish::Complete)
}
#[test]
fn confirmed_partial_restart_preserves_native_prefix_without_refill() -> Fallible<()> {
    evaluate_lifecycle(Finish::Recover)
}
#[test]
fn partial_remainder_cancel_settles_reservation_and_preserves_protection() -> Fallible<()> {
    evaluate_lifecycle(Finish::Kill)
}
#[test]
fn partial_a_keeps_owner_after_b_activation_and_cancels_remainder_once() -> Fallible<()> {
    evaluate_lifecycle(Finish::Swap)
}
#[test]
fn partial_checkpoint_swap_deactivation_cold_restart_and_a_rollback_keep_native_owner()
-> Fallible<()> {
    evaluate_lifecycle(Finish::ColdRollback)
}

fn evaluate_lifecycle(finish: Finish) -> Fallible<()> {
    let config = first::config()?;
    assert!(config.injections.is_empty() && config.recipes.is_empty());
    let cold_limits = if finish == Finish::ColdRollback {
        Some(market::read_cold_checkpoint_limits()?)
    } else {
        None
    };
    let (book, eth, bars) = first::history(6200)?;
    let last = bars.last().ok_or("bars")?[0].close_time()?;
    let sources = || {
        vec![
            first::source(&book, last, Symbol::BTC),
            first::source(&eth, last, Symbol::ETH),
        ]
    };
    let dir = tempfile::Builder::new().prefix("i43f2_").tempdir()?;
    let path = dir.path().join("ledger.sqlite3");
    let tape_root = dir.path().join("tape");
    let mut physical_tape = if finish == Finish::ColdRollback {
        Some(market::open_tape(&tape_root)?)
    } else {
        None
    };
    let mut kernel = Kernel::create(
        &config,
        sources(),
        Some(Box::new(WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        })),
    )?;
    assert!(kernel.state().orders.is_empty() && kernel.state().campaigns.is_empty());
    let mut tape = Tape {
        steps: Vec::new(),
        tape_hash: Digest32([7; 32]),
    };
    let mut partial = None;
    let mut original = None;
    let mut stop = None;
    let mut partial_index = None;
    let mut restarted = false;
    let mut generation_b = false;
    let mut deferred = None;
    let mut checkpoint = None;
    let mut rollback = None;
    let mut physical_end = None;
    for (index, bars) in bars.iter().enumerate() {
        let mut step = first::step(bars)?;
        if index == 0 {
            first::clear(&mut step)?;
        }
        let working = kernel
            .state()
            .orders
            .values()
            .find(|o| o.symbol == Symbol::BTC)
            .cloned();
        let consume = working.as_ref().and_then(|order| {
            let source = order.order.capture_source(step.batch.decision_at).ok()?;
            let q = source.fields().arms.queue?;
            if partial.is_none() && bars[0].low < order.order.resting_px()? {
                let units = order.order.target().0 / config.specs[&Symbol::BTC].step.0 / 3;
                Some(Qty(q.ahead.0 + units * config.specs[&Symbol::BTC].step.0))
            } else if finish == Finish::Complete && deferred.is_some() {
                let units = order.order.target().0 / config.specs[&Symbol::BTC].step.0 / 3;
                Some(Qty(
                    order.order.target().0 - units * config.specs[&Symbol::BTC].step.0
                ))
            } else {
                None
            }
        });
        if index >= 4561 {
            market::market(&mut step, index, consume)?;
        }
        if finish == Finish::Complete && consume.is_some() && deferred.is_none() {
            deferred = Some(step);
            continue;
        }
        if let Some(previous) = deferred.take() {
            // Two closed minutes arrive together inside the bounded input window. Each
            // keeps its own native fill slot; common management follows prefix consumption.
            let mut fields = step.batch.clone().into_fields();
            fields.events.extend(previous.batch.events.iter().cloned());
            step.payloads.extend(previous.payloads);
            step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
        }
        if partial_index.is_some_and(|p| index == p + 1) {
            match finish {
                Finish::Kill => market::kill(&mut step)?,
                Finish::Swap | Finish::ColdRollback => first::swap(
                    &mut step,
                    &kernel.state().package_registry,
                    kernel.state().authority.kill_epoch,
                )?,
                Finish::Complete => {}
                Finish::Recover => {}
            }
        }
        if finish == Finish::ColdRollback
            && let Some(p) = partial_index
        {
            if index == p + 2 {
                market::activate(&mut step, kernel.state(), Vec::new(), "f2-deactivate")?;
            } else if index == p + 3 {
                let active = config
                    .package_registry
                    .snapshot()
                    .active
                    .iter()
                    .filter(|binding| binding.key.id == "REFERENCE_A")
                    .cloned()
                    .collect::<Vec<_>>();
                assert_eq!(active.len(), 1, "reactivate the immutable original A body");
                rollback = Some(market::activate(
                    &mut step,
                    kernel.state(),
                    active,
                    "f2-rollback",
                )?);
            } else if index == p + 4 {
                first::add_payload(
                    &mut step,
                    crypto_runtime::kernel::event::EventPayload::PackageActivation(
                        rollback.clone().ok_or("original rollback command")?,
                    ),
                )?;
            }
        }
        if let Some(writer) = physical_tape.as_mut() {
            let receipt = writer.append(&crypto_runtime::decision_tape::encode_step(&step)?)?;
            physical_end = Some(receipt.seqs.ok_or("physical native cut")?.1);
        }
        let rows = kernel.step(&step.batch, &step.payloads)?;
        tape.steps.push(step);
        generation_b |= rows.iter().any(|r| {
            r.kind == K::PackageEvaluated
                && r.payload["package"]["key"]["id"] == "REFERENCE_B"
                && (r.payload["generation"] == 1
                    || r.payload["package"]["registry_generation"] == 1)
        });
        if finish == Finish::Complete
            && let Some(order) = &working
        {
            let fills: Vec<_> = rows
                .iter()
                .filter(|r| {
                    r.kind == K::FillObserved
                        && r.payload["intent_hash"] == order.order.intent_hash().to_hex()
                })
                .collect();
            if fills.len() == 2 {
                assert_eq!(fills[0].payload["arm"], "QUEUE");
                let first_qty = fills[0].payload["qty_e8"]
                    .as_i64()
                    .ok_or("first quantity")?;
                assert!(first_qty > 0 && first_qty < order.order.target().0);
                assert!(
                    fills[0].payload["filled_at_us"].as_i64()
                        < fills[1].payload["filled_at_us"].as_i64()
                );
                partial = Some(order.clone());
                original = Some(kernel.state().campaigns[&order.campaign_id].clone());
                break;
            }
        }
        if partial.is_none()
            && let Some(order) = kernel
                .state()
                .orders
                .values()
                .find(|o| o.order.booked().0 > 0 && o.order.booked() < o.order.target())
        {
            assert_eq!(order.order.fills().len(), 1);
            assert_eq!(order.order.fills()[0].arm, FillArm::Queue);
            assert!(order.order.booked().0 > 0 && order.order.booked() < order.order.target());
            assert_eq!(order.consumed_fills, 1);
            original = Some(kernel.state().campaigns[&order.campaign_id].clone());
            partial = Some(order.clone());
            partial_index = Some(index);
            verify_accounting_boundary(&kernel, &path)?;
            if finish != Finish::ColdRollback {
                restore_decision_owners(&mut kernel, &config, bars[0].close_time()?)?;
            }
        }
        if let Some(owner) = &original {
            market::validate_protected(kernel.state(), owner, &mut stop)?;
        }
        if finish == Finish::Recover && partial.is_some() && !restarted {
            let before = kernel.state().build_summary();
            let confirmation = kernel.confirmation();
            let chain = *kernel.chain();
            drop(kernel);
            let recovered = crypto_runtime::recovery::recover_kernel(
                &config,
                sources(),
                &tape,
                &path,
                dir.path(),
            )?;
            assert_eq!(recovered.next_step, tape.steps.len());
            assert_eq!(recovered.kernel.state().build_summary(), before);
            assert_eq!(recovered.kernel.confirmation(), confirmation);
            assert_eq!(*recovered.kernel.chain(), chain);
            kernel = recovered.kernel;
            let duplicate = tape.steps.last().ok_or("partial boundary")?;
            assert!(kernel.step(&duplicate.batch, &duplicate.payloads).is_err());
            assert_eq!(kernel.state().build_summary(), before);
            kernel.replace_sink(Some(Box::new(WriterSink {
                writer: open_ledger_writer(&path, config.run_key)?,
                watermark: Watermark::W0,
            })));
            restarted = true;
        }
        if finish == Finish::ColdRollback
            && let Some(p) = partial_index
        {
            let order = partial.as_ref().ok_or("original partial order")?;
            if index == p {
                // The native producer already requested cancellation in this actual partial cut.
                // The later Swap confirmation and deactivation remain original committed suffix.
                checkpoint = Some(market::record_pending_checkpoint(
                    &mut kernel,
                    dir.path(),
                    &tape_root,
                    physical_end.ok_or("Tape prefix")?,
                    tape.steps.len() as u64,
                    order,
                    cold_limits.ok_or("same approved cold checkpoint limits")?,
                )?);
                assert_eq!(kernel.state().package_registry.snapshot().generation, 0);
            } else if index == p + 1 {
                assert_eq!(kernel.state().package_registry.snapshot().generation, 1);
                assert!(
                    !kernel
                        .state()
                        .orders
                        .contains_key(&order.order.intent_hash())
                );
                let canceled = rows
                    .iter()
                    .filter(|row| {
                        row.kind == K::ShadowOrderCanceled
                            && row.payload["intent_hash"] == order.order.intent_hash().to_hex()
                    })
                    .collect::<Vec<_>>();
                assert_eq!(
                    canceled.len(),
                    1,
                    "the next original closed minute confirms cancellation"
                );
                assert_eq!(canceled[0].payload["booked_e8"], order.order.booked().0);
                assert!(
                    canceled[0].payload["cause"]
                        .as_str()
                        .ok_or("original cancel cause")?
                        .starts_with("PACKAGE_INELIGIBLE:")
                );
                assert!(rows.iter().all(|row| row.kind != K::FillObserved
                    || row.payload["intent_hash"] != order.order.intent_hash().to_hex()));
            } else if index == p + 2 {
                assert!(kernel.state().package_registry.snapshot().active.is_empty());
                assert_eq!(kernel.state().package_registry.snapshot().generation, 2);
                assert!(
                    !kernel
                        .state()
                        .orders
                        .contains_key(&order.order.intent_hash())
                );
                let held = &kernel.state().campaigns[&order.campaign_id];
                assert_eq!(held.inventory(), order.order.booked());
                let release = held
                    .budget
                    .released_reservation(order.reservation_id)
                    .ok_or("original cancel-confirmed reservation")?;
                assert_eq!(release.reservation.filled_qty, order.order.booked());
                assert!(release.unfilled_risk.0 > 0);
                assert_eq!(
                    held.budget.outstanding_risk()?,
                    crypto_domain::num::Money(0)
                );
                let pin = held.pin.package.as_ref().ok_or("original inactive A pin")?;
                assert!(kernel.state().package_registry.fetch_pinned(pin).is_ok());
                assert!(!kernel.state().package_registry.can_increase(
                    pin,
                    held.symbol,
                    held.stf,
                    &kernel.state().capabilities
                ));
                verify_accounting_boundary(&kernel, &path)?;
                physical_tape
                    .take()
                    .ok_or("original Tape writer")?
                    .close()?;
                kernel = market::recover_deactivated(
                    kernel,
                    &config,
                    sources(),
                    dir.path(),
                    market::ColdPrefix {
                        checkpoint_seq: checkpoint.ok_or("original full checkpoint")?,
                        physical_end: physical_end.ok_or("original physical end")?,
                        completed_steps: tape.steps.len() as u64,
                    },
                    cold_limits.ok_or("same approved cold checkpoint limits")?,
                )?;
                physical_tape = Some(market::open_tape(&tape_root)?);
                restarted = true;
            } else if index == p + 3 || index == p + 4 {
                let registry = &kernel.state().package_registry;
                assert_eq!(registry.snapshot().generation, 3);
                assert_eq!(registry.snapshot().active.len(), 1);
                assert_eq!(registry.snapshot().active[0].key.id, "REFERENCE_A");
                let held = &kernel.state().campaigns[&order.campaign_id];
                assert_eq!(held.inventory(), order.order.booked());
                assert_eq!(held.ledger.fees_paid(), order.order.fills()[0].fee);
                assert!(
                    !kernel
                        .state()
                        .orders
                        .contains_key(&order.order.intent_hash())
                );
                let pin = held.pin.package.as_ref().ok_or("original A pin")?;
                assert_eq!(registry.fetch_pinned(pin)?.manifest().ir_hash, pin.ir_hash);
                assert!(registry.can_increase(
                    pin,
                    held.symbol,
                    held.stf,
                    &kernel.state().capabilities
                ));
                if index == p + 4 {
                    assert!(rows.iter().all(|row| row.kind != K::PackageActivation));
                    break;
                }
            }
        }
        if !matches!(finish, Finish::Swap | Finish::ColdRollback)
            && partial_index.is_some_and(|p| index > p + 2)
        {
            break;
        }
    }
    let order = partial.ok_or_else(|| {
        format!(
            "{finish:?}: no normal native partial; orders={:?}",
            kernel.state().orders
        )
    })?;
    let owner = original.ok_or("owner")?;
    assert_eq!(
        owner.pin.package.as_ref().ok_or("pin")?.key.id,
        "REFERENCE_A"
    );
    assert!(owner.thesis.is_some());
    validate_settlement(&kernel, &path, &order, finish)?;
    if finish == Finish::Swap {
        assert_eq!(kernel.state().package_registry.snapshot().generation, 1);
        assert!(generation_b, "B judged under generation 1");
    }
    if matches!(finish, Finish::Recover | Finish::ColdRollback) {
        assert!(restarted);
    }
    if let Some(writer) = physical_tape {
        writer.close()?;
    }
    Ok(())
}

fn restore_decision_owners(
    kernel: &mut Kernel<'_>,
    config: &crypto_runtime::kernel::KernelConfig,
    at: crypto_domain::num::Ts,
) -> Fallible<()> {
    use crypto_runtime::kernel::state::DecisionState;
    use crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits;
    let limits = CampaignSnapshotLimits {
        max_entries: 65536,
        max_string_bytes: 65536,
        protection: crypto_shadow::protection::ProtectionSnapshotLimits {
            max_pending_minutes: 4096,
            max_line_history: 4096,
            max_filled_versions: 4096,
        },
    };
    let snapshot = kernel.state().capture_snapshot(config, at, limits)?;
    let index = snapshot
        .orders
        .iter()
        .position(|(_, o)| o.stage.consumed_fills > 0)
        .ok_or("partial owner")?;
    let mut repeated_fill = snapshot.clone();
    repeated_fill.orders[index].1.stage.consumed_fills = 0;
    assert!(
        DecisionState::restore_snapshot_checked(repeated_fill, config, at, limits, None).is_err()
    );
    let mut duplicate = snapshot.clone();
    duplicate
        .orders
        .insert(index, snapshot.orders[index].clone());
    assert!(DecisionState::restore_snapshot_checked(duplicate, config, at, limits, None).is_err());
    let bytes = serde_json::to_vec(&snapshot)?;
    let restored = DecisionState::restore_snapshot_checked(
        serde_json::from_slice(&bytes)?,
        config,
        at,
        limits,
        None,
    )?;
    assert_eq!(
        serde_json::to_vec(&restored.capture_snapshot(config, at, limits)?)?,
        bytes
    );
    assert_eq!(restored.build_summary(), kernel.state().build_summary());
    kernel.restore_state(restored, *kernel.chain(), Some(at));
    let inputs = kernel.capture_input_snapshot(at)?;
    let bytes = serde_json::to_vec(&inputs)?;
    kernel.restore_input_snapshot_checked(
        serde_json::from_slice(&bytes)?,
        at,
        crypto_domain::snapshot::SnapshotLimits {
            max_entries: 65536,
            max_string_bytes: 65536,
        },
    )?;
    assert_eq!(
        serde_json::to_vec(&kernel.capture_input_snapshot(at)?)?,
        bytes
    );
    Ok(())
}

fn validate_settlement(
    kernel: &Kernel<'_>,
    path: &std::path::Path,
    order: &crypto_runtime::kernel::state::StageOrder,
    finish: Finish,
) -> Fallible<()> {
    assert!(
        !kernel
            .state()
            .orders
            .contains_key(&order.order.intent_hash())
    );
    let c = &kernel.state().campaigns[&order.campaign_id];
    let release = c
        .budget
        .released_reservation(order.reservation_id)
        .ok_or("reservation settled")?;
    let _ = release;
    let reader = LedgerReader::open(path, &LedgerPolicy::default())?;
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    let id = order.order.intent_hash().to_hex();
    let mut fills = Vec::new();
    let mut cancels = 0;
    let mut inputs = 0;
    for row in rows {
        let p: serde_json::Value = if let Some(reference) = row.external_payload() {
            serde_json::from_slice(&reader.read_external_payload(&reference)?)?
        } else {
            row.payload_value()?
        };
        if p["intent_hash"] != id {
            continue;
        }
        if row.kind == K::FillObserved {
            fills.push(p.clone());
        }
        if row.kind == K::ShadowOrderCanceled {
            cancels += 1;
        }
        if p["schema"] == "crypto.v3.ConsumedOrderInputs.v1" {
            let digest: Digest32 = serde_json::from_value(p["input_digest"].clone())?;
            assert_eq!(
                digest,
                canonical_digest("crypto.v3.OrderMarketInputs.v1", &p["inputs"])?
            );
            inputs += 1;
        }
    }
    assert_eq!(fills.len(), if finish == Finish::Complete { 2 } else { 1 });
    let total: i64 = fills.iter().filter_map(|p| p["qty_e8"].as_i64()).sum();
    assert_eq!(
        total,
        if finish == Finish::Complete {
            order.order.target().0
        } else {
            order.order.booked().0
        }
    );
    assert_eq!(cancels, usize::from(finish != Finish::Complete));
    assert!(inputs >= 2, "post and native fill input evidence");
    verify_accounting_boundary(kernel, path)?;
    Ok(())
}
