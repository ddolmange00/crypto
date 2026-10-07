//! Context layer ① ② (PLAN I38-a · I38-b; `crypto_runtime::replay::context`): on the lake's real
//! context streams the inputs reach their consumers, nothing admitted after `decision_at` is read
//! (PIT, I1), and each context arm (⑳ ㉑ ㉒ ㉓) changes the kernel's decisions; the liquidation map
//! (㉓) changes card evidence only — card creation, gates and funnel are the same with it off.
mod kernel_fixture;

use std::collections::{BTreeMap, BTreeSet};

use crypto_data::barrier::BarrierPolicy;
use crypto_domain::capability::CapabilityState;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::strategy_activation::ActivePackage;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::transition::DurableTransitionKind;
use crypto_runtime::dump::{DumpSource, LakeMonths};
use crypto_runtime::replay::context::{
    ContextSeries, ContextSwitches, admit_at_barrier, read_context,
};
use crypto_runtime::replay::kernel_run::execute_kernel_run_observed;
use crypto_runtime::replay::kernel_run::{KERNEL_ENGINE_VERSION, KernelRunSpec};
use crypto_runtime::strategy_registry::AdmissionPurpose;
use crypto_runtime::strategy_registry::bootstrap::RegistryDeclaration;
use crypto_scenario::evidence::{EvidenceProvider, EvidenceVerdict};
use crypto_store::holdout::HoldoutLedger;
use kernel_fixture::*;

/// `card.funding_interval` (the book's 8 h unit).
const EIGHT_HOURS: Dur = Dur(8 * 3_600_000_000);

fn load_btc_context(from_us: i64, to_us: i64) -> Fallible<ContextSeries> {
    let root = repo_root();
    let ledger = HoldoutLedger::load(&root.join("config/v3/holdout_ledger.jsonl"))?;
    let source = DumpSource {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        lake_root: root.join("data/lake"),
        ledger: root.join("config/v3/holdout_ledger.jsonl"),
        from_us,
        to_us,
    };
    let lake = LakeMonths::open(&source, &ledger)?;
    Ok(ContextSeries::load(&lake, from_us, to_us)?)
}

/// The series as it stood at `at`: only rows admitted by then.
fn cut_at(series: &ContextSeries, at: Ts) -> ContextSeries {
    ContextSeries {
        trades: series
            .trades
            .iter()
            .filter(|m| m.available_at <= at)
            .copied()
            .collect(),
        funding: series
            .funding
            .iter()
            .filter(|p| p.admitted_at <= at)
            .copied()
            .collect(),
        positioning: series
            .positioning
            .iter()
            .filter(|p| p.admitted_at <= at)
            .copied()
            .collect(),
        ..series.clone()
    }
}

/// Admission (module docs "PIT"): a row is read at the first 1m barrier `B` with
/// `available_at ≤ B + barrier_timeout` — never before its own close, never before the archive's
/// `available_at` minus the barrier window.
#[test]
fn context_rows_are_admitted_at_their_barrier_never_before_available() -> Fallible<()> {
    let barrier = BarrierPolicy::INITIAL;
    let minute = Dur::MINUTE.0;
    // trades (close + 100 ms) and settlements on the grid (close + 3 s): their close;
    // positioning (open + 60 s + 240 s): T + 5m; 1 µs past the window: the next barrier.
    assert_eq!(
        admit_at_barrier(Ts(AUG_2026 + minute + 100_000), &barrier)?,
        Ts(AUG_2026 + minute)
    );
    assert_eq!(
        admit_at_barrier(Ts(AUG_2026 + minute + 3_000_000), &barrier)?,
        Ts(AUG_2026 + minute)
    );
    assert_eq!(
        admit_at_barrier(Ts(AUG_2026 + minute + 3_000_001), &barrier)?,
        Ts(AUG_2026 + 2 * minute)
    );
    let series = load_btc_context(AUG_2026, AUG_2026 + 31 * 24 * HOUR)?;
    let (trades, funding, positioning) = series.counts();
    assert!(
        trades > 40_000 && funding > 80 && positioning > 8_000,
        "{trades} {funding} {positioning}"
    );
    for m in &series.trades {
        assert!(m.available_at.0 >= m.open_time.0 + minute && m.available_at.0 % minute == 0);
    }
    for p in &series.funding {
        assert!(p.admitted_at >= p.funding_time && p.admitted_at.0 % minute == 0);
    }
    for p in &series.positioning {
        assert_eq!(
            p.admitted_at.0,
            p.snapshot_at.0 + 5 * minute,
            "snapshot T read at T + 5m"
        );
    }
    Ok(())
}

/// Every provider reads its inputs on a covered month (FUNDING READY, RF4 · RF6 never UNKNOWN, RF3
/// with a verdict, micro lists at every step), and a step's reading is the reading of the series cut
/// at that step (no row admitted later changes it: PIT, I1).
#[test]
fn context_inputs_reach_every_provider_and_read_nothing_after_decision_at() -> Fallible<()> {
    let from = AUG_2026 + 24 * HOUR;
    let series = load_btc_context(AUG_2026 - 2 * 24 * HOUR, AUG_2026 + 31 * 24 * HOUR)?;
    let switches = ContextSwitches::V3_INITIAL;
    let mut verdicts: BTreeMap<(EvidenceProvider, EvidenceVerdict), usize> = BTreeMap::new();
    let (mut steps, mut micro) = (0usize, 0usize);
    for index in 0..30 * 24 {
        let at = Ts(from + index * HOUR);
        let reading = read_context(&series, switches, at, EIGHT_HOURS)?;
        assert_eq!(reading.funding, Some(CapabilityState::Ready), "{at:?}");
        assert!(reading.funding_per_interval.is_some());
        for record in &reading.providers {
            *verdicts
                .entry((record.provider, record.verdict))
                .or_default() += 1;
        }
        micro += usize::from(reading.micro.is_some());
        steps += 1;
        if index % 6 == 0 {
            let cut = read_context(&cut_at(&series, at), switches, at, EIGHT_HOURS)?;
            assert_eq!(
                reading, cut,
                "a row admitted after {at:?} changed the reading"
            );
        }
    }
    let count = |provider, verdict| verdicts.get(&(provider, verdict)).copied().unwrap_or(0);
    for provider in [EvidenceProvider::Rf4, EvidenceProvider::Rf6] {
        assert_eq!(
            count(provider, EvidenceVerdict::Unknown),
            0,
            "{provider:?}: {verdicts:?}"
        );
    }
    let rf3_read = steps * 2 - count(EvidenceProvider::Rf3, EvidenceVerdict::Unknown);
    assert!(
        rf3_read > 0,
        "RF3 never got its crowd z and taker flow: {verdicts:?}"
    );
    assert_eq!(micro, steps);
    Ok(())
}

/// What one kernel replay put on its cards: decision hash, evidence items by source, revisions still
/// tagged FUNDING_ESTIMATED, and the count of each durable transition kind.
struct CardTally {
    hash: String,
    sources: BTreeMap<String, usize>,
    estimated: usize,
    kinds: BTreeMap<String, usize>,
}

fn tally_cards(switches: ContextSwitches) -> Fallible<(String, BTreeMap<String, usize>, usize)> {
    let tally = tally_cards_full(switches)?;
    Ok((tally.hash, tally.sources, tally.estimated))
}

/// Explicit framework fixture membership; operational startup remains intentionally inactive.
/// These sealed current-engine bodies pass the original registry admission and native data gates.
fn context_registry(spec: &mut KernelRunSpec) -> Fallible<tempfile::TempDir> {
    let mut declaration: RegistryDeclaration =
        toml::from_str(&std::fs::read_to_string(&spec.registry_manifest)?)?;
    let catalog = crypto_runtime::bundle_cli::load_bundle_catalog_bounded(
        &spec.strategies_root,
        declaration.limits.max_package_versions,
        declaration.limits.max_frozen_bytes,
    )?;
    declaration.purpose = AdmissionPurpose::FrameworkQualification;
    declaration.initial.generation = 0;
    declaration.initial.active.clear();
    for id in ["REFERENCE_A", "REFERENCE_B"] {
        let mut matching = catalog.iter().filter(|(key, bundle)| {
            key.id == id && bundle.ir().engine_version == KERNEL_ENGINE_VERSION
        });
        let (_, bundle) = matching
            .next()
            .ok_or("missing current-engine context fixture bundle")?;
        if matching.next().is_some() {
            return Err("ambiguous current-engine context fixture bundle".into());
        }
        declaration.initial.active.push(ActivePackage {
            key: bundle.manifest().key.clone(),
            content_hash: bundle.manifest().content_hash,
            ir_hash: bundle.manifest().ir_hash,
            // Fixture total order only; both packages retain their native regime/create programs.
            priority: 5,
            symbols: BTreeSet::from([Symbol::BTC]),
            scenario_tfs: spec.stfs.iter().copied().collect(),
        });
    }
    let fixture = tempfile::Builder::new()
        .prefix("crypto_context_registry_")
        .tempdir()?;
    spec.registry_manifest = fixture.path().join("registry.toml");
    std::fs::write(&spec.registry_manifest, toml::to_string(&declaration)?)?;
    Ok(fixture)
}

fn tally_cards_full(switches: ContextSwitches) -> Fallible<CardTally> {
    let mut spec = lake_spec("context_arm", AUG_20_2026, 4, true);
    spec.policies.context = switches;
    let _registry = context_registry(&mut spec)?;
    let mut sources: BTreeMap<String, usize> = BTreeMap::new();
    let mut estimated = 0usize;
    let mut kinds: BTreeMap<String, usize> = BTreeMap::new();
    let mut observe = |_: Ts, chained: &[crypto_runtime::chain::DurableTransition]| {
        for transition in chained {
            *kinds.entry(format!("{:?}", transition.kind)).or_default() += 1;
        }
        for transition in chained.iter().filter(|t| {
            matches!(
                t.kind,
                DurableTransitionKind::ScenarioCreated | DurableTransitionKind::ScenarioRevised
            )
        }) {
            let payload = &transition.payload;
            for list in ["supporting_evidence", "conflicting_evidence"] {
                for item in payload[list].as_array().into_iter().flatten() {
                    let source = item["source"].as_str().unwrap_or("?").to_string();
                    *sources.entry(source).or_default() += 1;
                }
            }
            let tags = payload["tags"].as_array().into_iter().flatten();
            estimated += tags
                .filter(|tag| tag.as_str() == Some("FUNDING_ESTIMATED"))
                .count();
        }
    };
    let outcome = execute_kernel_run_observed(&spec, None, None, &mut observe)?;
    Ok(CardTally {
        hash: outcome.decision_hash,
        sources,
        estimated,
        kinds,
    })
}

/// ㉑ ㉒ (with ㉓ ㉕ ㉘ ㉙) OFF removes every evidence item from the cards, ⑳ OFF brings FUNDING_ESTIMATED back;
/// each arm changes the DecisionHash of the same Tape. `options_context`/`cross_venue_context` (PLAN I38-e) join
/// "quiet" here too: this window's real DVOL backfill now gives a `VOL_REGIME` reading, so leaving either switch
/// on would make `sources_quiet` non-empty for a reason unrelated to this test's own four arms.
#[test]
fn evidence_reaches_the_cards_and_each_context_arm_changes_the_decisions() -> Fallible<()> {
    let on = ContextSwitches::V3_INITIAL;
    let (hash_on, sources_on, estimated_on) = tally_cards(on)?;
    let (hash_quiet, sources_quiet, _) = tally_cards(ContextSwitches {
        providers: false,
        micro: false,
        liquidation: false,
        macro_regime: false,
        options_context: false,
        cross_venue_context: false,
        ..on
    })?;
    let (hash_fallback, _, estimated_off) = tally_cards(ContextSwitches {
        funding: false,
        ..on
    })?;
    let micro_items: usize = ["CVD", "TAKER_SHARE", "OFI"]
        .iter()
        .map(|source| sources_on.get(*source).copied().unwrap_or(0))
        .sum();
    assert!(
        micro_items > 0,
        "no micro item reached a card: {sources_on:?}"
    );
    assert!(sources_quiet.is_empty(), "{sources_quiet:?}");
    assert_eq!(estimated_on, 0, "FUNDING READY on a covered window");
    assert!(estimated_off > 0);
    assert_ne!(hash_on, hash_quiet);
    assert_ne!(hash_on, hash_fallback);
    Ok(())
}

/// ㉓ (PLAN I38-b): the liquidation map puts `LIQ_PRESSURE` items (D_ESTIMATED) on cards whose anchor
/// zone holds a cluster; switching it off removes exactly those items and changes the DecisionHash,
/// while every durable transition kind keeps its count (no card created, gated, triggered or
/// expired differently) — the reason the switch is default ON (a strength modifier, OBS-03 #7).
#[test]
fn liquidation_map_changes_card_evidence_only() -> Fallible<()> {
    let on = tally_cards_full(ContextSwitches::V3_INITIAL)?;
    let off = tally_cards_full(ContextSwitches {
        liquidation: false,
        ..ContextSwitches::V3_INITIAL
    })?;
    let items = on.sources.get("LIQ_PRESSURE").copied().unwrap_or(0);
    assert!(
        items > 0,
        "no LIQ_PRESSURE item reached a card: {:?}",
        on.sources
    );
    assert_eq!(off.sources.get("LIQ_PRESSURE"), None);
    let mut without = on.sources.clone();
    without.remove("LIQ_PRESSURE");
    assert_eq!(without, off.sources, "the other evidence is untouched");
    assert_eq!(on.kinds, off.kinds, "same transitions of every kind");
    assert_ne!(on.hash, off.hash);
    Ok(())
}
