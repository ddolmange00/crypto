//! Current-cut producer retention must preserve a naturally created partial campaign through
//! an authenticated full checkpoint, package swap, new map closes and eventual management.
#[allow(dead_code)] // Shared lifecycle fixture; this target exercises its owned-history branch.
mod book_partial_fixture;
#[allow(dead_code)]
mod first_trade_fixture;
mod kernel_fixture;

use book_partial_fixture as market;
use crypto_domain::{
    num::{Qty, Ts},
    shadow::FillArm,
    symbol::Symbol,
};
use crypto_map::producers::StreamLimits;
use crypto_runtime::{
    chain::HashChain,
    kernel::{Kernel, KernelConfig, OwnedSymbolSource, ledger::WriterSink, state::CampaignState},
    replay::{context::EMPTY_CONTEXT, kernel_run::TapeStep},
};
use crypto_store::ledger::{LedgerPolicy, LedgerReader, Watermark};
use first_trade_fixture as first;
use kernel_fixture::{Fallible, HOUR, SYNTH_START, open_ledger_writer};
use std::path::Path;

struct Reference {
    cuts: Vec<(TapeStep, HashChain)>,
    partial_index: usize,
    campaign: CampaignState,
    summary: serde_json::Value,
}

fn writer(path: &Path, config: &KernelConfig) -> Fallible<Box<WriterSink>> {
    Ok(Box::new(WriterSink {
        writer: open_ledger_writer(path, config.run_key)?,
        watermark: Watermark::W0,
    }))
}

fn reference(config: &KernelConfig, path: &Path) -> Fallible<Reference> {
    let (btc, eth, bars) = first::history(6200)?;
    let last = bars.last().ok_or("last fixture cut")?[0].close_time()?;
    let mut kernel = Kernel::create(
        config,
        vec![
            first::source(&btc, last, Symbol::BTC),
            first::source(&eth, last, Symbol::ETH),
        ],
        Some(writer(path, config)?),
    )?;
    let mut original = None;
    let mut partial_index = None;
    let mut cuts = Vec::new();
    let mut stop = None;
    for (index, bars) in bars.iter().enumerate() {
        let mut step = first::step(bars)?;
        if index == 0 {
            first::clear(&mut step)?;
        }
        let order = kernel
            .state()
            .orders
            .values()
            .find(|o| o.symbol == Symbol::BTC);
        let consume = order.and_then(|order| {
            let source = order.order.capture_source(step.batch.decision_at).ok()?;
            let queue = source.fields().arms.queue?;
            if original.is_none() && bars[0].low < order.order.resting_px()? {
                let units = order.order.target().0 / config.specs[&Symbol::BTC].step.0 / 3;
                Some(Qty(
                    queue.ahead.0 + units * config.specs[&Symbol::BTC].step.0
                ))
            } else {
                None
            }
        });
        if index >= 4561 {
            market::market(&mut step, index, consume)?;
        }
        if partial_index.is_some_and(|p| index == p + 1) {
            first::swap(
                &mut step,
                &kernel.state().package_registry,
                kernel.state().authority.kill_epoch,
            )?;
        }
        kernel.step(&step.batch, &step.payloads)?;
        if original.is_none()
            && let Some(order) = kernel
                .state()
                .orders
                .values()
                .find(|o| o.order.booked().0 > 0 && o.order.booked() < o.order.target())
        {
            assert_eq!(order.order.fills().len(), 1);
            assert_eq!(order.order.fills()[0].arm, FillArm::Queue);
            assert_eq!(order.consumed_fills, 1);
            original = Some(kernel.state().campaigns[&order.campaign_id].clone());
            partial_index = Some(index);
        }
        if let Some(original) = &original {
            market::validate_protected(kernel.state(), original, &mut stop)?;
        }
        cuts.push((step, *kernel.chain()));
    }
    Ok(Reference {
        cuts,
        partial_index: partial_index.ok_or("real partial fill required")?,
        campaign: original.ok_or("actual campaign required")?,
        summary: serde_json::to_value(kernel.state().build_summary())?,
    })
}

fn owned_sources() -> Fallible<Vec<OwnedSymbolSource<'static>>> {
    #[derive(serde::Deserialize)]
    struct Limits {
        stream: StreamLimits,
    }
    let limits: Limits = toml::from_str(include_str!("../../../config/v3/resident.toml"))?;
    let (btc, eth, decisions) = first::history(0)?;
    assert!(
        decisions.is_empty(),
        "seed contains no future decision bars"
    );
    Ok([(Symbol::BTC, btc), (Symbol::ETH, eth)]
        .into_iter()
        .map(|(symbol, book)| OwnedSymbolSource {
            symbol,
            book,
            history_start: Ts(SYNTH_START - 1120 * 24 * HOUR),
            last_close: Ts(SYNTH_START),
            context: &EMPTY_CONTEXT,
            limits: limits.stream,
        })
        .collect())
}

#[test]
fn retained_native_map_keeps_partial_pin_and_full_checkpoint_continuation() -> Fallible<()> {
    let config = first::config()?;
    assert!(config.injections.is_empty() && config.recipes.is_empty());
    let root = tempfile::Builder::new()
        .prefix("stream-campaign-retention-")
        .tempdir()?;
    let reference = reference(&config, &root.path().join("reference.sqlite3"))?;
    eprintln!(
        "stream campaign reference complete: cuts={} partial_index={}",
        reference.cuts.len(),
        reference.partial_index
    );
    // The cumulative reference kernel has been dropped before expanding the native seed.
    let ledger = root.path().join("ledger.sqlite3");
    let mut kernel =
        Kernel::create_owned(&config, owned_sources()?, Some(writer(&ledger, &config)?))?;
    let tape_root = root.path().join("tape");
    let mut tape = market::open_tape(&tape_root)?;
    let mut stop = None;
    let mut restored = false;
    for (index, (step, expected)) in reference.cuts.iter().enumerate() {
        let receipt = tape.append(&crypto_runtime::decision_tape::encode_step(step)?)?;
        kernel.step(&step.batch, &step.payloads)?;
        assert_eq!(
            *kernel.chain(),
            *expected,
            "full cumulative reference at cut {index}"
        );
        if index >= reference.partial_index {
            market::validate_protected(kernel.state(), &reference.campaign, &mut stop)?;
        }
        if index == reference.partial_index {
            let original_order = kernel
                .state()
                .orders
                .values()
                .find(|o| o.campaign_id == reference.campaign.campaign_id && o.order.booked().0 > 0)
                .ok_or("native partial source")?
                .clone();
            let limits = market::read_cold_checkpoint_limits()?;
            let seq = market::record_pending_checkpoint(
                &mut kernel,
                root.path(),
                &tape_root,
                receipt.seqs.ok_or("physical cut")?.1,
                index as u64 + 1,
                &original_order,
                limits,
            )?;
            let summary = kernel.state().build_summary();
            let chain = *kernel.chain();
            drop(kernel);
            let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
            let loaded =
                crypto_runtime::kernel::snapshot::artifact::read_kernel_checkpoint_bounded(
                    root.path(),
                    &reader,
                    seq,
                    config.run_key,
                    limits.artifact,
                    limits.kernel.owner,
                )?;
            assert_eq!(loaded.completed_steps(), index as u64 + 1);
            kernel = Kernel::restore_captured_owned_state(
                &config,
                owned_sources()?,
                loaded.into_captured(),
                &reader,
                seq,
                limits.kernel,
            )?;
            assert_eq!(*kernel.chain(), chain);
            assert_eq!(kernel.state().build_summary(), summary);
            assert_eq!(
                kernel.state().orders[&original_order.order.intent_hash()].consumed_fills,
                1
            );
            kernel.replace_sink(Some(writer(&ledger, &config)?));
            restored = true;
        }
    }
    assert!(restored);
    assert_eq!(
        serde_json::to_value(kernel.state().build_summary())?,
        reference.summary
    );
    assert!(kernel.state().package_registry.snapshot().generation >= 1);
    assert!(kernel.quarantined().is_empty());
    tape.close()?;
    let reader = LedgerReader::open(&ledger, &LedgerPolicy::default())?;
    assert_eq!(reader.verify()?.chain.head, kernel.chain().head());
    Ok(())
}
