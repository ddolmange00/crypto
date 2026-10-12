//! F-1 synthetic bars through the real producers; no injected map, card, regime or inventory.
use super::kernel_fixture;
use crypto_domain::bar::Bar;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::strategy_activation::{ActivePackage, RegistrySnapshot};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::bundle_cli::load_bundle_catalog;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::kernel::KernelConfig;
use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
use crypto_runtime::replay::kernel_run::{KERNEL_ENGINE_VERSION, TapeStep};
use crypto_runtime::strategy_registry::{
    AdmissionPurpose, PackageRegistry, RegistryContext, RegistryLimits,
};
use crypto_scenario::bundle::BundleCatalog;
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::recipe::CampaignCommonBounds;
use kernel_fixture::{Fallible, HOUR, MINUTE, SYNTH_START};
use std::collections::BTreeSet;

pub fn config() -> Fallible<KernelConfig> {
    let mut config = kernel_fixture::synthetic_config()?;
    config.specs.insert(
        Symbol::ETH,
        crypto_runtime::perf::campaign::build_spec(Venue::BinanceUm, Symbol::ETH, &config.mmr)?,
    );
    // unverified initial: synthetic capital scarcity; both requests fit separately,
    // but the existing common allocation must rank one out. No approval guard changes.
    config.policies.risk.r_fraction = crypto_domain::num::Rate(15_000_000);
    // F-1's synthetic history anchors on single D1 pivots, which block only under the v58 table;
    // the kernel contracts its users exercise (orders, kill latch, recovery, partial fills) do not
    // depend on the blocking rule, so the fixture keeps the v58 arm. D-45 itself is tested in
    // `crypto-map/tests/views_blocking_d45.rs`.
    config.policies.map.blocking_rule = crypto_map::policy::BlockingRule::TfFloor;
    kernel_fixture::apply_v59_strategy_arms(&mut config.policies);
    let loaded = load_bundle_catalog(&kernel_fixture::repo_root().join("strategies"))?;
    let mut catalog = BundleCatalog::default();
    let mut active = Vec::new();
    for (_, bundle) in loaded.iter().filter(|(key, b)| {
        matches!(key.id.as_str(), "REFERENCE_A" | "REFERENCE_B")
            && b.ir().engine_version == KERNEL_ENGINE_VERSION
    }) {
        active.push(ActivePackage {
            key: bundle.manifest().key.clone(),
            content_hash: bundle.manifest().content_hash,
            ir_hash: bundle.manifest().ir_hash,
            priority: 5,
            symbols: BTreeSet::from([Symbol::BTC, Symbol::ETH]),
            scenario_tfs: BTreeSet::from([Tf::H1, Tf::H4]),
        });
        catalog.insert(bundle.clone())?;
    }
    config.package_registry = PackageRegistry::create(
        catalog,
        RegistryContext {
            available: AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
            common_policy_hash: canonical_digest(
                "crypto.v3.BundleCommonPolicy.v1",
                &(ScenarioPolicy::v3_initial(), CampaignCommonBounds::INITIAL),
            )?,
            policy_fingerprint: Digest32([3; 32]),
            config_hash: config.config_hash,
            symbols: BTreeSet::from([Symbol::BTC, Symbol::ETH]),
            scenario_tfs: BTreeSet::from([Tf::H1, Tf::H4]),
            capabilities: [Symbol::BTC, Symbol::ETH]
                .into_iter()
                .map(|s| ((Some(s), Capability::Ohlcv1m), CapabilityState::Ready))
                .collect(),
            purpose: AdmissionPurpose::FrameworkQualification,
        },
        RegistryLimits {
            max_package_versions: 4,
            max_frozen_bytes: 256 * 1024,
            max_active: 4,
            max_command_receipts: 8,
            // Same request bound as config/v3/strategy_registry.v1.toml.
            max_request_bytes: 64 * 1024,
        },
        RegistrySnapshot {
            generation: 0,
            active,
        },
    )?;
    Ok(config)
}

fn price(minute: i64) -> f64 {
    let h = minute as f64 / 60.0;
    10_000.0
        * (0.005 * h / 24.0).exp()
        * (1.0
            + 0.08 * (std::f64::consts::TAU * h / 336.0).sin()
            + 0.02 * (std::f64::consts::TAU * h / 48.0).sin()
            + 0.001 * (std::f64::consts::TAU * h / 0.5).sin())
}
pub fn bar(minute: i64) -> Fallible<Bar> {
    let (open, close) = if (4800..4890).contains(&minute) {
        (10810.0, 10810.0)
    } else {
        (price(minute), price(minute + 1))
    };
    // The naturally created H4 support lies at 10,732..10,775. A first touch, then a
    // sweep/reclaim, then a retest exercise real LSM, trigger and native fill producers.
    if matches!(minute, 4561 | 4563 | 4565) {
        let low = if minute == 4563 { 10720.0 } else { 10760.0 };
        return kernel_fixture::minute_bar(
            SYNTH_START + minute * MINUTE,
            open,
            open.max(close) + 0.5,
            low,
            close,
        );
    }
    kernel_fixture::minute_bar(
        SYNTH_START + minute * MINUTE,
        open,
        open.max(close) + 0.5,
        open.min(close) - 0.5,
        close,
    )
}
// 1,120 days supplies the monthly trend warmup; daily materialization keeps hot bars bounded.
pub fn history(minutes: i64) -> Fallible<(BarBook, BarBook, Vec<Vec<Bar>>)> {
    let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    let mut eth = BarBook::new(Venue::BinanceUm, Symbol::ETH)?;
    let mut decisions = Vec::new();
    for minute in -1120 * 24 * 60..minutes {
        let bar = bar(minute)?;
        book.apply_minute(bar.clone())?;
        let mut fields = bar.clone().into_fields();
        fields.series_id.symbol = Symbol::ETH;
        // The second market shares the warm shape, then closes below its H4 support.
        let level = |m: i64| {
            if m < 4530 {
                price(m)
            } else if m < 4560 {
                price(4530) + (10700.0 - price(4530)) * (m - 4530) as f64 / 30.0
            } else if m < 4890 {
                10700.0
            } else {
                price(m)
            }
        };
        fields.open = kernel_fixture::px(level(minute));
        fields.close = kernel_fixture::px(level(minute + 1));
        fields.high = kernel_fixture::px(level(minute).max(level(minute + 1)) + 0.5);
        fields.low = kernel_fixture::px(level(minute).min(level(minute + 1)) - 0.5);
        let eth_bar = Bar::try_from(fields)?;
        eth.apply_minute(eth_bar.clone())?;
        if minute >= 0 {
            decisions.push(vec![bar.clone(), eth_bar]);
        }
        if (minute + 1) % 1440 == 0 {
            book.materialize_through(bar.close_time()?)?;
            eth.materialize_through(bar.close_time()?)?;
        }
    }
    book.materialize_through(Ts(SYNTH_START + minutes * MINUTE))?;
    eth.materialize_through(Ts(SYNTH_START + minutes * MINUTE))?;
    Ok((book, eth, decisions))
}
pub fn add_payload(step: &mut TapeStep, payload: EventPayload) -> Fallible<()> {
    add_symbol_payload(step, payload, None)
}
pub fn add_symbol_payload(
    step: &mut TapeStep,
    payload: EventPayload,
    symbol: Option<Symbol>,
) -> Fallible<()> {
    let at = step.batch.decision_at;
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol,
            source_event_time: None,
            available_at: at,
            ingest_seq: None,
            provenance: crypto_domain::envelope::Provenance::ADirect,
        },
        &payload,
    )?;
    step.payloads.insert(envelope.event_id, payload);
    let mut fields = step.batch.clone().into_fields();
    fields.events.push(envelope);
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    Ok(())
}
pub fn clear(step: &mut TapeStep) -> Fallible<()> {
    use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
    add_payload(
        step,
        EventPayload::Operator(OperatorCommand::try_from(OperatorCommandFields {
            seq: 1,
            nonce: "f1-clear".into(),
            command: OperatorCommandKind::KillClear,
            reason: "isolated technical reference".into(),
            requested_by: "fixture".into(),
            requested_at_us: step.batch.decision_at,
        })?),
    )
}
pub fn source(
    book: &BarBook,
    last: Ts,
    symbol: Symbol,
) -> crypto_runtime::kernel::SymbolSource<'_> {
    crypto_runtime::kernel::SymbolSource {
        symbol,
        book,
        history_start: Ts(SYNTH_START - 1120 * 24 * HOUR),
        last_close: last,
        context: &crypto_runtime::replay::context::EMPTY_CONTEXT,
    }
}

pub fn swap(step: &mut TapeStep, registry: &PackageRegistry, kill_epoch: u64) -> Fallible<()> {
    use crypto_domain::strategy_activation::{ACTIVATION_SCHEMA, PackageActivation};
    add_payload(
        step,
        EventPayload::PackageActivation(PackageActivation {
            schema: ACTIVATION_SCHEMA.into(),
            command_id: "f1-swap".into(),
            // Exercise the existing CAS size boundary on this actual swap receipt.
            // This legal opaque nonce changes no strategy or fill semantics.
            nonce: "n".repeat(crypto_store::ledger::ROW_PAYLOAD_LIMIT_BYTES + 1),
            requested_at: step.batch.decision_at,
            expected_generation: registry.snapshot().generation,
            expected_kill_epoch: kill_epoch,
            active: registry
                .snapshot()
                .active
                .iter()
                .filter(|p| p.key.id == "REFERENCE_B")
                .cloned()
                .collect(),
        }),
    )
}

pub fn step(bars: &[Bar]) -> Fallible<TapeStep> {
    use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
    let at = bars.first().ok_or("bars")?.close_time()?;
    let mut payloads = crypto_runtime::kernel::event::StepPayloads::new();
    let mut events = Vec::new();
    let present_mask = bars.iter().map(|b| b.series_id.symbol).collect();
    for (index, bar) in bars.iter().enumerate() {
        let payload = EventPayload::Bar(bar.clone());
        let envelope = build_envelope(
            EnvelopeFacts {
                venue: Venue::BinanceUm,
                symbol: Some(bar.series_id.symbol),
                source_event_time: None,
                available_at: at,
                ingest_seq: Some(index as u64),
                provenance: crypto_domain::envelope::Provenance::ADirect,
            },
            &payload,
        )?;
        payloads.insert(envelope.event_id, payload);
        events.push(envelope);
    }
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: at,
        boundary: at,
        events,
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary: at,
            present_mask,
            closed_at: at,
        })?,
    })?;
    Ok(TapeStep { batch, payloads, execution: None })
}

pub fn capability(step: &mut TapeStep, state: CapabilityState, symbol: Symbol) -> Fallible<()> {
    add_symbol_payload(
        step,
        EventPayload::Capability(crypto_runtime::kernel::event::CapabilityFact {
            capability: Capability::Ohlcv1m,
            state,
        }),
        Some(symbol),
    )
}
