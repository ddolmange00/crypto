//! I41 registry + actual Tape/ledger/recovery. No operational store or market-data process.
#[path = "../../crypto-scenario/tests/book_fixture/mod.rs"]
mod book_fixture;
mod kernel_fixture;
use crypto_domain::capability::{Capability, CapabilityState};
use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{Digest32, canonical_digest};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
use crypto_domain::strategy::{AvailablePrimitives, PackageKey};
use crypto_domain::strategy_activation::{
    ACTIVATION_SCHEMA, ActivationVerdict, ActivePackage, PackageActivation, RegistrySnapshot,
};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::kernel::event::{
    EnvelopeFacts, EventPayload, StepPayloads, build_envelope, sort_step_events,
};
use crypto_runtime::kernel::ledger::WriterSink;
use crypto_runtime::kernel::{Kernel, KernelConfig};
use crypto_runtime::recovery::{build_checkpoint_body, recover_kernel, write_checkpoint_file};
use crypto_runtime::replay::kernel_run::{KERNEL_ENGINE_VERSION, Tape, TapeStep};
use crypto_runtime::strategy_registry::{
    AdmissionPurpose, PackageRegistry, RegistryContext, RegistryLimits,
};
use crypto_scenario::bundle::{BundleCatalog, compile_bundle};
use crypto_scenario::cards::policy::ScenarioPolicy;
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
use crypto_store::ledger::Watermark;
use std::collections::{BTreeMap, BTreeSet};
type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
#[path = "package_binding_fixture/catalog.rs"]
mod fixture_catalog;

fn catalog() -> Fallible<BundleCatalog> {
    fixture_catalog::load_catalog()
}
fn limits() -> RegistryLimits {
    RegistryLimits {
        max_package_versions: 14,
        // Current + original archive only; retain the existing bounded byte budget.
        max_frozen_bytes: 256 * 1024,
        max_active: 4,
        max_command_receipts: 8,
        max_request_bytes: 16 * 1024,
    }
}
fn context() -> Fallible<RegistryContext> {
    Ok(RegistryContext {
        available: AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
        common_policy_hash: canonical_digest(
            "crypto.v3.BundleCommonPolicy.v1",
            &(ScenarioPolicy::v3_initial(), CampaignCommonBounds::INITIAL),
        )?,
        policy_fingerprint: Digest32([3; 32]),
        config_hash: Digest32([0; 32]),
        symbols: BTreeSet::from([Symbol::BTC]),
        scenario_tfs: BTreeSet::from([Tf::H1, Tf::H4]),
        capabilities: BTreeMap::from([(
            (Some(Symbol::BTC), Capability::Ohlcv1m),
            CapabilityState::Ready,
        )]),
        purpose: AdmissionPurpose::FrameworkQualification,
    })
}
fn registry() -> Fallible<PackageRegistry> {
    Ok(PackageRegistry::create(
        catalog()?,
        context()?,
        limits(),
        RegistrySnapshot::default(),
    )?)
}
fn binding(id: &str) -> Fallible<ActivePackage> {
    let key = PackageKey {
        id: id.to_string(),
        version: "0.39.0".to_string(),
    };
    let catalog = catalog()?;
    let bundle = catalog.fetch(&key).ok_or("missing reference bundle")?;
    Ok(ActivePackage {
        key,
        content_hash: bundle.manifest().content_hash,
        ir_hash: bundle.manifest().ir_hash,
        priority: 5,
        symbols: BTreeSet::from([Symbol::BTC]),
        scenario_tfs: BTreeSet::from([Tf::H1]),
    })
}
fn request(id: &str, generation: u64, active: Vec<ActivePackage>) -> PackageActivation {
    PackageActivation {
        schema: ACTIVATION_SCHEMA.to_string(),
        command_id: id.to_string(),
        nonce: format!("nonce-{id}"),
        requested_at: Ts(kernel_fixture::SYNTH_START),
        expected_generation: generation,
        expected_kill_epoch: 1,
        active,
    }
}
fn apply(
    registry: &mut PackageRegistry,
    request: &PackageActivation,
) -> Fallible<crypto_runtime::strategy_registry::CommandResult> {
    Ok(registry.apply_activation(
        request,
        Ts(kernel_fixture::SYNTH_START + 60_000_000),
        Ts(kernel_fixture::SYNTH_START),
        1,
        &BTreeMap::new(),
    )?)
}

#[test]
fn checkpoint_rebind_keeps_old_pins_refusals_nonces_and_live_readiness() -> Fallible<()> {
    let bootstrap = registry()?;
    let mut original = bootstrap.clone();
    let first = request("checkpoint-a", 0, vec![binding("REFERENCE_A")?]);
    apply(&mut original, &first)?;
    let old = original
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::SbR,
            CardKind::SB,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("original pin")?;
    apply(
        &mut original,
        &request("checkpoint-b", 1, vec![binding("REFERENCE_B")?]),
    )?;
    let stale = request("checkpoint-stale", 0, Vec::new());
    apply(&mut original, &stale)?;
    let at = Ts(kernel_fixture::SYNTH_START + 60_000_000);
    let snapshot = original.capture_owner_snapshot(at)?;
    let bytes = serde_json::to_vec(&snapshot)?;
    let mut restored =
        bootstrap.restore_owner_snapshot_checked(serde_json::from_slice(&bytes)?, at)?;
    assert_eq!(restored.journal(), original.journal());
    assert_eq!(restored.fetch_pinned(&old)?.manifest().ir_hash, old.ir_hash);
    assert!(!restored.can_increase(&old, Symbol::BTC, Tf::H1, &BTreeMap::new()));
    assert_eq!(apply(&mut restored, &first)?, apply(&mut original, &first)?);
    assert_eq!(apply(&mut restored, &stale)?, apply(&mut original, &stale)?);
    let next = request("checkpoint-next", 2, vec![binding("REFERENCE_A")?]);
    assert_eq!(apply(&mut restored, &next)?, apply(&mut original, &next)?);
    let current = restored
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::SbR,
            CardKind::SB,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("current pin")?;
    let missing = BTreeMap::from([(
        (Some(Symbol::BTC), Capability::Ohlcv1m),
        CapabilityState::Missing,
    )]);
    assert!(!restored.can_increase(&current, Symbol::BTC, Tf::H1, &missing));
    assert!(
        restored.fetch_pinned(&current).is_ok(),
        "input loss cannot remove pinned management body"
    );
    let snapshot = restored.capture_owner_snapshot(at)?;
    assert_eq!(
        bootstrap
            .restore_owner_snapshot_checked(snapshot, at)?
            .state_hash()?,
        original.state_hash()?
    );
    Ok(())
}

#[test]
fn checkpoint_rebind_refuses_missing_generation_receipt_and_foreign_context() -> Fallible<()> {
    let bootstrap = registry()?;
    let mut live = bootstrap.clone();
    apply(&mut live, &request("a", 0, vec![binding("REFERENCE_A")?]))?;
    apply(&mut live, &request("b", 1, vec![binding("REFERENCE_B")?]))?;
    let at = Ts(kernel_fixture::SYNTH_START + 60_000_000);
    let valid = live.capture_owner_snapshot(at)?;
    let mut cases = Vec::new();
    let mut bad = valid.clone();
    bad.binding_hash = Digest32([9; 32]);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.journal.generations.remove(&1);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.journal.receipts.remove("a");
    cases.push(bad);
    let mut bad = valid.clone();
    bad.journal.receipts.get_mut("a").ok_or("a")?.applied_at = Ts(at.0 + 1);
    cases.push(bad);
    let mut bad = valid.clone();
    bad.journal.receipts.get_mut("b").ok_or("b")?.nonce = "nonce-a".into();
    cases.push(bad);
    let mut bad = valid.clone();
    bad.journal.snapshot.active.clear();
    cases.push(bad);
    for bad in cases {
        assert!(bootstrap.restore_owner_snapshot_checked(bad, at).is_err());
    }
    let mut other_context = context()?;
    other_context.config_hash = Digest32([8; 32]);
    let foreign = PackageRegistry::create(
        catalog()?,
        other_context,
        limits(),
        RegistrySnapshot::default(),
    )?;
    assert!(foreign.restore_owner_snapshot_checked(valid, at).is_err());
    Ok(())
}

#[test]
fn swap_deactivate_keep_complete_old_body_and_new_generation_selects_b() -> Fallible<()> {
    let mut registry = registry()?;
    assert_eq!(
        apply(
            &mut registry,
            &request("a", 0, vec![binding("REFERENCE_A")?])
        )?
        .receipt
        .verdict,
        ActivationVerdict::Applied
    );
    let old = registry
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::SbR,
            CardKind::SB,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("A pin")?;
    assert_eq!(old.registry_generation, 1);
    assert!(registry.can_increase(&old, Symbol::BTC, Tf::H1, &BTreeMap::new()));
    assert_eq!(
        apply(
            &mut registry,
            &request("b", 1, vec![binding("REFERENCE_B")?])
        )?
        .receipt
        .verdict,
        ActivationVerdict::Applied
    );
    assert!(
        registry
            .select_pins(
                Symbol::BTC,
                Tf::H1,
                CardVariant::SbR,
                CardKind::SB,
                &BTreeMap::new()
            )?
            .is_empty()
    );
    let new = registry
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::RbR,
            CardKind::RB,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("B pin")?;
    assert_eq!(new.registry_generation, 2);
    assert!(!registry.can_increase(&old, Symbol::BTC, Tf::H1, &BTreeMap::new()));
    assert_eq!(
        registry.fetch_pinned(&old)?.ir().recipes["A"].package.id,
        "A"
    );
    apply(&mut registry, &request("empty", 2, Vec::new()))?;
    assert!(!registry.can_increase(&new, Symbol::BTC, Tf::H1, &BTreeMap::new()));
    assert_eq!(
        registry.fetch_pinned(&new)?.ir().recipes["B"].package.id,
        "B"
    );
    let mut altered = old.clone();
    altered.ir_hash = Digest32([9; 32]);
    assert!(registry.fetch_pinned(&altered).is_err());
    altered = old.clone();
    altered.registry_generation = 0;
    assert!(registry.fetch_pinned(&altered).is_err());
    assert_eq!(old.registry_generation, 1);
    Ok(())
}

#[test]
fn idempotency_generation_epoch_partial_application_and_budget_fail_closed() -> Fallible<()> {
    let mut registry = registry()?;
    let original = request("a", 0, vec![binding("REFERENCE_A")?]);
    let first = apply(&mut registry, &original)?;
    let repeat = apply(&mut registry, &original)?;
    assert!(repeat.duplicate);
    assert_eq!(first.receipt, repeat.receipt);
    let stable = registry.snapshot().clone();
    let mut conflict = original.clone();
    conflict.active.clear();
    assert!(matches!(
        apply(&mut registry, &conflict)?.receipt.verdict,
        ActivationVerdict::Refused(_)
    ));
    let mut stale = request("epoch", 1, Vec::new());
    stale.expected_kill_epoch = 0;
    assert!(matches!(
        apply(&mut registry, &stale)?.receipt.verdict,
        ActivationVerdict::Refused(_)
    ));
    let mut bad = binding("REFERENCE_B")?;
    bad.ir_hash = Digest32([0; 32]);
    assert!(matches!(
        apply(
            &mut registry,
            &request("partial", 1, vec![binding("REFERENCE_A")?, bad])
        )?
        .receipt
        .verdict,
        ActivationVerdict::Refused(_)
    ));
    assert_eq!(stable, *registry.snapshot());
    for i in 0..8 {
        let _ = apply(
            &mut registry,
            &request(&format!("stale-{i}"), 0, Vec::new()),
        )?;
    }
    assert_eq!(
        registry.journal().receipts.len(),
        limits().max_command_receipts
    );
    assert!(matches!(
        apply(&mut registry, &request("overflow", 1, Vec::new()))?
            .receipt
            .verdict,
        ActivationVerdict::Refused(_)
    ));
    assert!(apply(&mut registry, &original)?.duplicate);
    assert_eq!(stable, *registry.snapshot());
    let mut oversized = request("large", 1, Vec::new());
    oversized.nonce = "x".repeat(limits().max_request_bytes + 1);
    assert!(apply(&mut registry, &oversized).is_err());
    assert_eq!(stable, *registry.snapshot());
    Ok(())
}

#[test]
fn scope_lifecycle_policy_required_inputs_and_numeric_generation_are_checked() -> Fallible<()> {
    let mut registry = registry()?;
    for change in 0..5 {
        let mut active = binding("REFERENCE_A")?;
        match change {
            0 => active.symbols = BTreeSet::from([Symbol::ETH]),
            1 => active.scenario_tfs = BTreeSet::from([Tf::M15]),
            2 => active.content_hash = Digest32([0; 32]),
            3 => active.key.version = "99.0.0".to_string(),
            _ => active.symbols.clear(),
        }
        assert!(matches!(
            apply(
                &mut registry,
                &request(&format!("bad-{change}"), 0, vec![active])
            )?
            .receipt
            .verdict,
            ActivationVerdict::Refused(_)
        ));
        assert!(registry.snapshot().active.is_empty());
    }
    let mut missing = context()?;
    missing.capabilities.clear();
    assert!(
        PackageRegistry::create(
            catalog()?,
            missing,
            limits(),
            RegistrySnapshot {
                generation: 0,
                active: vec![binding("REFERENCE_A")?]
            }
        )
        .is_err()
    );
    let observed = BTreeMap::from([((None, Capability::Ohlcv1m), CapabilityState::Stale)]);
    let answer = registry.apply_activation(
        &request("stale-cap", 0, vec![binding("REFERENCE_A")?]),
        Ts(kernel_fixture::SYNTH_START),
        Ts(kernel_fixture::SYNTH_START),
        1,
        &observed,
    )?;
    assert!(matches!(
        answer.receipt.verdict,
        ActivationVerdict::Refused(_)
    ));
    let mut promoted = context()?;
    promoted.purpose = AdmissionPurpose::PromotedPaper;
    assert!(
        PackageRegistry::create(
            catalog()?,
            promoted,
            limits(),
            RegistrySnapshot {
                generation: 0,
                active: vec![binding("REFERENCE_A")?]
            }
        )
        .is_err()
    );
    let mut incompatible = context()?;
    incompatible.common_policy_hash = Digest32([8; 32]);
    assert!(
        PackageRegistry::create(
            catalog()?,
            incompatible,
            limits(),
            RegistrySnapshot {
                generation: 0,
                active: vec![binding("REFERENCE_A")?]
            }
        )
        .is_err()
    );
    assert!(
        PackageRegistry::create(
            catalog()?,
            context()?,
            limits(),
            RegistrySnapshot {
                generation: u64::MAX,
                active: Vec::new()
            }
        )
        .is_err()
    );
    let mut max = PackageRegistry::create(
        catalog()?,
        context()?,
        limits(),
        RegistrySnapshot {
            generation: i64::MAX as u64,
            active: Vec::new(),
        },
    )?;
    let before = max.snapshot().clone();
    assert!(apply(&mut max, &request("max", i64::MAX as u64, Vec::new())).is_err());
    assert_eq!(before, *max.snapshot());
    Ok(())
}

#[test]
fn declared_priority_and_key_tie_break_are_independent_of_catalog_order() -> Fallible<()> {
    let mut dependencies = RecipeCatalog::default();
    dependencies.insert(compile_package(include_str!(
        "../../../strategies/packages/A/1.0.0/strategy.toml"
    ))?)?;
    // The engine-current body (0.52.0, kernel.v61): an older body pinned to another engine is
    // refused by `bundle.compatibility` (only engine strings differ from 0.39.0).
    let first = compile_bundle(
        include_str!("../../../strategies/packages/REFERENCE_A/0.52.0/bundle.toml"),
        &dependencies,
        &AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?;
    let text = include_str!("../../../strategies/packages/REFERENCE_A/0.52.0/bundle.toml")
        .replace("id = \"REFERENCE_A\"", "id = \"REFERENCE_SECOND\"");
    let second = compile_bundle(
        &text,
        &dependencies,
        &AvailablePrimitives::v3_initial(KERNEL_ENGINE_VERSION),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?;
    for (priority, winner) in [(10, "REFERENCE_SECOND"), (5, "REFERENCE_A")] {
        let active = vec![
            ActivePackage {
                key: first.manifest().key.clone(),
                content_hash: first.manifest().content_hash,
                ir_hash: first.manifest().ir_hash,
                priority: 5,
                symbols: BTreeSet::from([Symbol::BTC]),
                scenario_tfs: BTreeSet::from([Tf::H1]),
            },
            ActivePackage {
                key: second.manifest().key.clone(),
                content_hash: second.manifest().content_hash,
                ir_hash: second.manifest().ir_hash,
                priority,
                symbols: BTreeSet::from([Symbol::BTC]),
                scenario_tfs: BTreeSet::from([Tf::H1]),
            },
        ];
        let mut selections = Vec::new();
        for reverse in [false, true] {
            let mut catalog = BundleCatalog::default();
            let mut bodies = [first.clone(), second.clone()];
            let mut active = active.clone();
            if reverse {
                bodies.reverse();
                active.reverse();
            }
            for body in bodies {
                catalog.insert(body)?;
            }
            let registry = PackageRegistry::create(
                catalog,
                context()?,
                limits(),
                RegistrySnapshot {
                    generation: 1,
                    active,
                },
            )?;
            selections.push(verify_candidate_order(&registry, winner)?);
        }
        assert_eq!(selections[0], selections[1]);
    }
    Ok(())
}

fn verify_candidate_order(
    registry: &PackageRegistry,
    winner: &str,
) -> Fallible<Vec<crypto_domain::strategy_activation::PackagePin>> {
    use crypto_domain::trend::{Alignment, Direction, MapBias, MapBiasSource};
    use crypto_scenario::book::{CardPackageRequest, CardPackageSelector};
    use crypto_scenario::bundle::facts::{FactSnapshot, Observation, TrendObservation};
    let at = book_fixture::hour(1);
    let trends = [TrendObservation {
        tf: Tf::H4,
        value: Some(book_fixture::trend(
            Tf::H4,
            MapBias::Up,
            MapBiasSource::D1,
            Direction::Up,
        )),
        available_at: book_fixture::hour(0),
        valid_until: book_fixture::hour(4),
    }];
    let observed = BTreeMap::new();
    let selector = crypto_runtime::strategy_registry::RegistryCardSelector {
        current: registry,
        previous: registry,
        observed: &observed,
        previous_observed: &observed,
        barrier: at,
        previous_barrier: None,
    };
    let selected = selector.select(CardPackageRequest {
        decision_at: at,
        symbol: Symbol::BTC,
        scenario_tf: Tf::H1,
        variant: CardVariant::SbR,
        kind: CardKind::SB,
        alignment: Alignment::With,
        facts: FactSnapshot {
            trends: &trends,
            capabilities: Some(&book_fixture::caps_ready()),
            grade: Some(Observation {
                value: crypto_domain::level::Grade::Major,
                available_at: at,
                valid_until: None,
            }),
            ..FactSnapshot::default()
        },
    })?;
    assert_eq!(selected.binding.ok_or("winner")?.pin.key.id, winner);
    assert_eq!(
        selected.assessments.len(),
        2,
        "the selector evaluates the eligible loser too"
    );
    assert!(selected.assessments.iter().all(|a| a.eligible));
    assert_eq!(
        selected.assessments[1].drop_reason.as_deref(),
        Some("PACKAGE_PRIORITY_RANKED_OUT")
    );
    assert!(
        selected
            .assessments
            .iter()
            .all(|a| !a.readiness.ready() && !a.readiness.research.promoted)
    );
    Ok(selected
        .assessments
        .into_iter()
        .map(|a| *a.package)
        .collect())
}

fn command_step(request: PackageActivation, at: Ts, symbol: Option<Symbol>) -> Fallible<TapeStep> {
    let payload = EventPayload::PackageActivation(request);
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: Venue::BinanceUm,
            symbol,
            source_event_time: None,
            available_at: at,
            ingest_seq: None,
            provenance: Provenance::ADirect,
        },
        &payload,
    )?;
    let payloads = StepPayloads::from([(envelope.event_id, payload)]);
    let batch = StepBatch::try_from(StepBatchFields {
        decision_at: at,
        boundary: at,
        events: vec![envelope],
        barrier: BarrierClosed::try_from(BarrierClosedFields {
            boundary: at,
            present_mask: BTreeSet::new(),
            closed_at: at,
        })?,
    })?;
    Ok(TapeStep { batch, payloads, execution: None })
}
fn configured_kernel() -> Fallible<KernelConfig> {
    let mut config = kernel_fixture::synthetic_config()?;
    config.package_registry = registry()?;
    Ok(config)
}

#[test]
fn actual_kernel_tape_receipts_checkpoint_and_recovery_keep_registry_and_kill_latch() -> Fallible<()>
{
    let config = configured_kernel()?;
    let dir = tempfile::Builder::new()
        .prefix("crypto_i41_registry_")
        .tempdir()?;
    let ledger = dir.path().join("ledger.sqlite3");
    let a = request("a", 0, vec![binding("REFERENCE_A")?]);
    let steps = vec![
        command_step(
            a.clone(),
            Ts(kernel_fixture::SYNTH_START + 60_000_000),
            None,
        )?,
        command_step(a, Ts(kernel_fixture::SYNTH_START + 120_000_000), None)?,
        command_step(
            request("b", 1, vec![binding("REFERENCE_B")?]),
            Ts(kernel_fixture::SYNTH_START + 180_000_000),
            None,
        )?,
    ];
    let (journal, head, summary, confirmation);
    {
        let sink = WriterSink {
            writer: kernel_fixture::open_ledger_writer(&ledger, config.run_key)?,
            watermark: Watermark::W0,
        };
        let mut kernel = Kernel::create(&config, Vec::new(), Some(Box::new(sink)))?;
        let authority = kernel.state().authority.clone();
        for (index, step) in steps.iter().enumerate() {
            let rows = kernel.step(&step.batch, &step.payloads)?;
            if index == 1 {
                assert!(rows.is_empty());
            } else {
                use crypto_domain::transition::DurableTransitionKind as K;
                assert_eq!(
                    rows.iter().map(|r| r.kind).collect::<Vec<_>>(),
                    vec![K::PackageActivation, K::AccountingBoundary]
                );
                kernel_fixture::verify_accounting_boundary(&kernel, &ledger)?;
            }
        }
        assert_eq!(kernel.state().authority, authority);
        assert!(kernel.state().campaigns.is_empty());
        assert!(kernel.state().orders.is_empty());
        let at = steps[2].batch.decision_at;
        let body = build_checkpoint_body(&kernel, config.run_key, 3, at)?;
        let file = write_checkpoint_file(dir.path(), "checkpoints", &body)?;
        kernel.record_checkpoint(file, at)?;
        journal = kernel.state().package_registry.journal().clone();
        head = kernel.chain().head();
        summary = kernel.state().build_summary();
        confirmation = kernel.confirmation();
    }
    let tape = Tape {
        steps,
        tape_hash: Digest32([7; 32]),
    };
    let recovered = recover_kernel(&config, Vec::new(), &tape, &ledger, dir.path())?;
    assert_eq!(recovered.next_step, 3);
    assert_eq!(recovered.verified, 4);
    assert_eq!(recovered.kernel.confirmation(), confirmation);
    recovered
        .kernel
        .state()
        .package_registry
        .validate_journal(&journal)?;
    assert_eq!(recovered.kernel.chain().head(), head);
    assert_eq!(recovered.kernel.state().build_summary(), summary);
    Ok(())
}

#[test]
fn future_or_symbol_scoped_activation_has_no_kernel_mutation() -> Fallible<()> {
    let config = configured_kernel()?;
    let at = Ts(kernel_fixture::SYNTH_START + 60_000_000);
    let symbol_scoped = command_step(request("scope", 0, Vec::new()), at, Some(Symbol::BTC))?;
    assert!(sort_step_events(&symbol_scoped.batch, &symbol_scoped.payloads).is_err());
    let mut future = request("future", 0, Vec::new());
    future.requested_at = Ts(at.0 + 1);
    let future = command_step(future, at, None)?;
    let mut kernel = Kernel::create(&config, Vec::new(), None)?;
    let before = kernel.state().build_summary();
    assert!(kernel.step(&future.batch, &future.payloads).is_err());
    assert_eq!(before, kernel.state().build_summary());
    Ok(())
}
