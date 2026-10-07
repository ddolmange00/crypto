//! Replay determinism and the ledger's chain (PLAN I32 C80-06 · C80-05; ARCHITECTURE §5-7 · §5-9
//! · §6-2; T38 T92 T117): two runs of one Tape in parallel threads (each run single-threaded) give
//! one DecisionHash; shuffling the events inside each barrier changes nothing; the ledger's
//! `chain_head` equals the in-memory chain; a lagging ledger commits P0 rows first and flags
//! protection only while a P0 row waits.
mod kernel_fixture;

use std::cell::RefCell;
use std::rc::Rc;

use crypto_domain::symbol::Symbol;
use crypto_runtime::kernel::Kernel;
use crypto_runtime::kernel::ledger::{LedgerSink, LedgerSinkError, WriterSink};
use crypto_runtime::replay::kernel_run::{
    Tape, execute_kernel_run, execute_kernel_run_observed, load_kernel_run,
};
use crypto_store::ledger::{
    LedgerLane, LedgerPolicy, LedgerReader, TransitionRecord, Watermark, lane_of,
};
use kernel_fixture::*;

#[test]
fn t38_t92_two_parallel_runs_of_one_tape_give_one_decision_hash() -> Fallible<()> {
    let spec = lake_spec("determinism", AUG_20_2026, 7, true);
    let handles: Vec<_> = (0..2)
        .map(|_| {
            let spec = spec.clone();
            std::thread::spawn(move || execute_kernel_run(&spec, None).map_err(|e| e.to_string()))
        })
        .collect();
    let outcomes = handles
        .into_iter()
        .map(|h| h.join().map_err(|_| "run thread panicked")?)
        .collect::<Result<Vec<_>, _>>()?;
    assert_eq!(outcomes[0].run_key, outcomes[1].run_key);
    assert_eq!(outcomes[0].decision_hash, outcomes[1].decision_hash);
    assert!(outcomes[0].transitions > 0);
    Ok(())
}

#[test]
fn t92_shuffled_events_inside_each_barrier_give_the_same_decision_hash() -> Fallible<()> {
    let mut spec = lake_spec("shuffle", AUG_20_2026, 1, true);
    spec.symbols = vec![Symbol::BTC, Symbol::ETH];
    let plain = execute_kernel_run(&spec, None)?;
    let reverse = |tape: Tape| {
        let mut tape = tape;
        for step in &mut tape.steps {
            let mut fields = step.batch.clone().into_fields();
            fields.events.reverse();
            if let Ok(batch) = crypto_domain::step::StepBatch::try_from(fields) {
                step.batch = batch;
            }
        }
        tape
    };
    let shuffled = execute_kernel_run_observed(&spec, None, Some(&reverse), &mut |_, _| {})?;
    assert_eq!(plain.tape_hash, shuffled.tape_hash);
    assert_eq!(plain.decision_hash, shuffled.decision_hash);
    Ok(())
}

#[test]
fn c80_05_the_ledger_chain_head_is_the_in_memory_decision_hash() -> Fallible<()> {
    let spec = lake_spec("ledger", AUG_20_2026, 7, true);
    let loaded = load_kernel_run(&spec, None)?;
    let dir = tempfile::TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let sink = WriterSink {
        writer: open_ledger_writer(&path, loaded.config.run_key)?,
        watermark: Watermark::W0,
    };
    let mut kernel = Kernel::create(
        &loaded.config,
        loaded.build_sources()?,
        Some(Box::new(sink)),
    )?;
    for step in &loaded.tape.steps {
        kernel.step(&step.batch, &step.payloads)?;
    }
    let (head, count) = (kernel.chain().head(), kernel.chain().count());
    drop(kernel);
    let tail = LedgerReader::open(&path, &LedgerPolicy::default())?.verify()?;
    assert_eq!(tail.chain.head, head);
    assert_eq!(tail.chain.last_seq, count);
    let plain = execute_kernel_run(&spec, None)?;
    assert_eq!(
        plain.decision_hash,
        head.to_hex(),
        "ledger or not, one DecisionHash"
    );
    Ok(())
}

/// A sink that refuses every batch with a non-P0 row while `blocked` holds, and every batch at
/// all while `frozen` holds; it records what it accepted.
struct LaggingSink {
    blocked: Rc<RefCell<bool>>,
    frozen: Rc<RefCell<bool>>,
    accepted: Rc<RefCell<Vec<Vec<LedgerLane>>>>,
}

impl LedgerSink for LaggingSink {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        let lanes: Vec<LedgerLane> = batch.iter().map(|r| lane_of(r.kind)).collect();
        if *self.frozen.borrow()
            || (*self.blocked.borrow() && lanes.iter().any(|l| *l != LedgerLane::P0))
        {
            return Err(LedgerSinkError::Lagging(
                "bulk write in progress".to_string(),
            ));
        }
        self.accepted.borrow_mut().push(lanes);
        Ok(())
    }
}

#[test]
fn t117_p0_rows_commit_ahead_of_a_lagging_bulk_and_protection_is_flagged_only_while_p0_waits()
-> Fallible<()> {
    let spec = lake_spec("t117", AUG_20_2026, 7, true);
    let loaded = load_kernel_run(&spec, None)?;
    // The barriers that produce a P0 row, from an unlagged run.
    let mut p0_steps = std::collections::BTreeSet::new();
    let mut reference = Kernel::create(&loaded.config, loaded.build_sources()?, None)?;
    for (index, step) in loaded.tape.steps.iter().enumerate() {
        let chained = reference.step(&step.batch, &step.payloads)?;
        if chained.iter().any(|t| lane_of(t.kind) == LedgerLane::P0) {
            p0_steps.insert(index);
        }
    }
    let (first_p0, last_p0) = (
        *p0_steps.first().ok_or("a P0 row")?,
        *p0_steps.last().ok_or("a P0 row")?,
    );
    let (blocked, frozen) = (Rc::new(RefCell::new(true)), Rc::new(RefCell::new(false)));
    let accepted = Rc::new(RefCell::new(Vec::new()));
    let sink = LaggingSink {
        blocked: blocked.clone(),
        frozen: frozen.clone(),
        accepted: accepted.clone(),
    };
    let mut kernel = Kernel::create(
        &loaded.config,
        loaded.build_sources()?,
        Some(Box::new(sink)),
    )?;
    let steps = &loaded.tape.steps;
    for (index, step) in steps.iter().enumerate() {
        // The bulk write blocks every non-P0 batch until the last P0 barrier; the ledger is
        // frozen outright at the first P0 barrier.
        *blocked.borrow_mut() = index <= last_p0;
        *frozen.borrow_mut() = index == first_p0;
        let chained = kernel.step(&step.batch, &step.payloads)?;
        let report = kernel.ledger_report();
        assert_eq!(report.protection_degraded, report.queued_p0 > 0);
        if index == first_p0 {
            assert!(
                report.protection_degraded,
                "a P0 row waits: protection flagged"
            );
            assert!(chained.is_empty());
        } else if index <= last_p0 {
            assert_eq!(report.queued_p0, 0, "P0 rows commit in their own step");
            assert!(chained.iter().all(|t| lane_of(t.kind) == LedgerLane::P0));
        }
    }
    let report = kernel.ledger_report();
    assert_eq!(
        report.queued, 0,
        "the backlog drains once the bulk write ends"
    );
    assert_eq!(kernel.chain().count(), reference.chain().count());
    assert_ne!(
        kernel.chain().head(),
        reference.chain().head(),
        "lag reorders lanes (module docs)"
    );
    let batches = accepted.borrow();
    let first_mixed = batches
        .iter()
        .position(|b| b.iter().any(|l| *l != LedgerLane::P0))
        .ok_or("non-P0 rows committed at the end")?;
    assert!(
        batches[..first_mixed]
            .iter()
            .all(|b| b.iter().all(|l| *l == LedgerLane::P0))
    );
    Ok(())
}

/// The ledger writer behind a sink that lags every non-P0 batch while `blocked` holds.
struct LaggingWriter {
    inner: WriterSink,
    blocked: Rc<RefCell<bool>>,
}

impl LedgerSink for LaggingWriter {
    fn append(&mut self, batch: &[TransitionRecord]) -> Result<(), LedgerSinkError> {
        if *self.blocked.borrow() && batch.iter().any(|r| lane_of(r.kind) != LedgerLane::P0) {
            return Err(LedgerSinkError::Lagging(
                "bulk write in progress".to_string(),
            ));
        }
        self.inner.append(batch)
    }
}

/// Index of the first barrier of `tape` after its first three hours (past the operator clear row
/// of the first barrier) that chains a P0 row, and the unlagged kernel's end.
fn run_reference<'a>(
    loaded: &'a crypto_runtime::replay::kernel_run::LoadedRun,
    tape: &Tape,
) -> Fallible<(usize, Kernel<'a>)> {
    let mut reference = Kernel::create(&loaded.config, loaded.build_sources()?, None)?;
    let mut first_p0 = None;
    for (index, step) in tape.steps.iter().enumerate() {
        let chained = reference.step(&step.batch, &step.payloads)?;
        if first_p0.is_none()
            && index >= 180
            && chained.iter().any(|t| lane_of(t.kind) == LedgerLane::P0)
        {
            first_p0 = Some(index);
        }
    }
    Ok((first_p0.ok_or("a P0 row")?, reference))
}

#[test]
fn s0_t117_a_crash_with_a_lagging_queue_recovers_to_the_ledger_head_and_the_queue_commits_after()
-> Fallible<()> {
    use crypto_domain::authority::{OperatorCommand, OperatorCommandFields, OperatorCommandKind};
    use crypto_domain::envelope::Provenance;
    use crypto_domain::ids::canonical_digest;
    use crypto_runtime::kernel::event::{EnvelopeFacts, EventPayload, build_envelope};
    use crypto_runtime::recovery::{DECISION_SUMMARY_TAG, recover_kernel};
    use crypto_runtime::replay::kernel_run::{build_kernel_config, compute_tape_hash};
    let spec = lake_spec("crash_queue", AUG_20_2026, 7, true);
    let mut loaded = load_kernel_run(&spec, None)?;
    // Deliberate native P0 evidence after the initial clear: queue recovery must not depend
    // on a particular market week opening a trade or producing a protection transition.
    let step = loaded
        .tape
        .steps
        .get_mut(360)
        .ok_or("six-hour fixture cut")?;
    let at = step.batch.decision_at;
    let payload = EventPayload::Operator(OperatorCommand::try_from(OperatorCommandFields {
        seq: 2,
        nonce: "crash-queue-six-hour-kill-entries".into(),
        command: OperatorCommandKind::KillEntries,
        reason: "isolated native P0 queue boundary".into(),
        requested_by: "fixture".into(),
        requested_at_us: at,
    })?);
    let envelope = build_envelope(
        EnvelopeFacts {
            venue: spec.venue,
            symbol: None,
            source_event_time: None,
            available_at: at,
            ingest_seq: None,
            provenance: Provenance::ADirect,
        },
        &payload,
    )?;
    step.payloads.insert(envelope.event_id, payload);
    let mut fields = step.batch.clone().into_fields();
    fields.events.push(envelope);
    step.batch = crypto_domain::step::StepBatch::try_from(fields)?;
    // The run namespace binds the final assembled Tape, including the operator command.
    loaded.tape.tape_hash = compute_tape_hash(&loaded.tape.steps)?;
    (loaded.config, loaded.fingerprint) = build_kernel_config(&spec, &loaded.tape)?;
    let (config, steps) = (&loaded.config, &loaded.tape.steps);
    let (first_p0, reference) = run_reference(&loaded, &loaded.tape)?;
    // The bulk lags from two hours before the first P0 row (which commits ahead of it) and the
    // process dies half an hour after it, with the bulk rows still queued.
    let (lag_from, crash) = (first_p0.saturating_sub(120), first_p0 + 30);
    let dir = tempfile::TempDir::new()?;
    let path = dir.path().join("ledger.sqlite3");
    let blocked = Rc::new(RefCell::new(false));
    {
        let inner = WriterSink {
            writer: open_ledger_writer(&path, config.run_key)?,
            watermark: Watermark::W0,
        };
        let sink = LaggingWriter {
            inner,
            blocked: blocked.clone(),
        };
        let mut kernel = Kernel::create(config, loaded.build_sources()?, Some(Box::new(sink)))?;
        for (index, step) in steps[..=crash].iter().enumerate() {
            *blocked.borrow_mut() = index >= lag_from;
            kernel.step(&step.batch, &step.payloads)?;
        }
        assert!(kernel.ledger_report().queued > 0, "the crash drops a queue");
    }
    let recovered = recover_kernel(
        config,
        loaded.build_sources()?,
        &loaded.tape,
        &path,
        dir.path(),
    )?;
    let tail = LedgerReader::open(&path, &LedgerPolicy::default())?.verify()?;
    assert_eq!(recovered.kernel.chain().head(), tail.chain.head);
    let next_step = recovered.next_step;
    let mut kernel = recovered.kernel;
    assert!(
        kernel.ledger_report().queued > 0,
        "the rows the ledger never received are queued again"
    );
    kernel.replace_sink(Some(Box::new(WriterSink {
        writer: open_ledger_writer(&path, config.run_key)?,
        watermark: Watermark::W0,
    })));
    for step in &steps[next_step..] {
        kernel.step(&step.batch, &step.payloads)?;
    }
    assert_eq!(kernel.ledger_report().queued, 0);
    let tail = LedgerReader::open(&path, &LedgerPolicy::default())?.verify()?;
    assert_eq!(tail.chain.head, kernel.chain().head());
    assert_eq!(
        kernel.chain().count(),
        reference.chain().count(),
        "every transition committed exactly once"
    );
    let summary =
        |k: &Kernel<'_>| canonical_digest(DECISION_SUMMARY_TAG, &k.state().build_summary());
    assert_eq!(
        summary(&kernel)?,
        summary(&reference)?,
        "decisions unchanged"
    );
    Ok(())
}

#[test]
fn s2_the_ledger_queue_is_bounded_flags_degraded_near_the_bound_and_refuses_the_next_step_at_it()
-> Fallible<()> {
    use crypto_runtime::kernel::{KernelError, LedgerQueuePolicy};
    let spec = lake_spec("bound", AUG_20_2026, 1, true);
    let mut loaded = load_kernel_run(&spec, None)?;
    let bound = LedgerQueuePolicy {
        max_queued_rows: 40,
        warn_permille: 500,
    };
    loaded.config.policies.ledger_queue = bound;
    let sink = LaggingSink {
        blocked: Rc::new(RefCell::new(true)),
        frozen: Rc::new(RefCell::new(true)),
        accepted: Rc::new(RefCell::new(Vec::new())),
    };
    let mut kernel = Kernel::create(
        &loaded.config,
        loaded.build_sources()?,
        Some(Box::new(sink)),
    )?;
    let (mut degraded_seen, mut refused) = (false, None);
    for (index, step) in loaded.tape.steps.iter().enumerate() {
        match kernel.step(&step.batch, &step.payloads) {
            Ok(_) => {
                let report = kernel.ledger_report();
                let near = report.queued * 1000 >= bound.max_queued_rows * 500;
                assert_eq!(report.queue_degraded, near, "{report:?}");
                degraded_seen |= near;
            }
            Err(KernelError::Ledger(_)) => {
                refused = Some(index);
                break;
            }
            Err(error) => return Err(error.into()),
        }
    }
    assert!(degraded_seen, "degraded before the bound");
    refused.ok_or("the bound is reached within the day")?;
    assert!(kernel.ledger_report().queued >= bound.max_queued_rows);
    assert_eq!(
        kernel.chain().count(),
        0,
        "a frozen ledger committed nothing"
    );
    Ok(())
}

/// Opt-in observation of the saved economic run, not a new strategy or an economic pass.
/// The original full-window identity is required before consuming any native prefix step.
mod original_xrp_scout_diagnostic {
    use super::*;
    use crypto_domain::ids::{CardId, RecipeId, canonical_digest, parse_u64_id};
    use crypto_domain::level::ApproachSide;
    use crypto_domain::num::{E8, Ts};
    use crypto_domain::scenario::EntryStage;
    use crypto_domain::snapshot::SnapshotLimits;
    use crypto_domain::symbol::CORE_SYMBOLS;
    use crypto_domain::transition::DurableTransitionKind;
    use crypto_map::atr::compute_wilder_atr;
    use crypto_map::lsm::LsmBook;
    use crypto_runtime::recovery::DECISION_SUMMARY_TAG;
    use crypto_runtime::replay::kernel_run::LoadedRun;
    use crypto_runtime::strategy_registry::bootstrap::RegistrySetup;
    use crypto_scenario::book::ScenarioBook;
    use crypto_scenario::trigger::{
        CardContext, EntryRules, FeedSlice, FeedStatus, Qualification, StageInputs, TrackFacts,
        TriggerBar, TriggerFeed, qualify_stage,
    };
    use serde_json::{Value, json};

    const ORIGINAL_CARD: &str = "d53a5a4d0d96a9e6";
    // Original native-package trace budget is 2 MiB plus the run summary. Observation rows
    // below reuse its 64 KiB row fence; no diagnostic affects any trading/resource policy.
    const REFERENCE_BYTES: u64 = 4 << 20;
    const ROW_BYTES: usize = 64 << 10;
    // Existing resident owner restore fences, not a larger or inferred owner allowance.
    const OWNER_LIMITS: SnapshotLimits = SnapshotLimits {
        max_entries: 20_000_000,
        max_string_bytes: 32 << 20,
    };

    #[test]
    #[ignore = "reads the existing full historical lake; root serializes this diagnostic"]
    fn original_aug20_xrp_scout_inputs_match_saved_v56_replay() -> Fallible<()> {
        use std::io::Read;
        let root = repo_root();
        let reference_path = root.join(
            "pipeline/results/session_20261006_resident_completion_assets/major_core5_basic_backtest_v56_1_0_9_11d.json",
        );
        let mut bytes = Vec::new();
        std::fs::File::open(reference_path)?
            .take(REFERENCE_BYTES + 1)
            .read_to_end(&mut bytes)?;
        assert!(
            bytes.len() as u64 <= REFERENCE_BYTES,
            "bounded saved summary"
        );
        let reference: Value = serde_json::from_slice(&bytes)?;
        let mut spec = lake_spec("perf_replay_BTC_ETH_SOL_XRP_BNB", AUG_20_2026, 11, true);
        spec.symbols = CORE_SYMBOLS.to_vec();
        spec.registry_manifest = root.join("config/v3/strategy_registry.major_draft.v1.toml");
        let registry = RegistrySetup::load(&spec.registry_manifest, &spec.strategies_root)?;
        crypto_runtime::replay::context::data_axes::DataAxisSwitches::from_providers(
            registry.read_selected_context_providers()?,
        )
        .apply(&mut spec.policies.context);
        let loaded = load_kernel_run(&spec, None)?;
        let actual_identity = [
            ("run_key", loaded.config.run_key.0.to_hex()),
            ("fingerprint_digest", loaded.fingerprint.digest()?.to_hex()),
            ("tape_hash", loaded.tape.tape_hash.to_hex()),
            (
                "package_set_hash",
                loaded.fingerprint.recipe_set_hash.to_hex(),
            ),
        ];
        for (field, actual) in &actual_identity {
            assert_eq!(
                Some(actual.as_str()),
                reference[*field].as_str(),
                "original {field}"
            );
        }
        assert_eq!(reference["steps"].as_u64(), Some(15_840));
        assert_eq!(loaded.tape.steps.len(), 15_840, "original full 11-day Tape");
        print_observation(
            &json!({"scope":"ORIGINAL_V56_FULL_SOURCE; PREFIX_ONLY; NO_ECONOMIC_PASS", "identity":actual_identity}),
        )?;
        let cuts = [
            15 * HOUR,
            16 * HOUR + 29 * MINUTE,
            16 * HOUR + 30 * MINUTE,
            16 * HOUR + 59 * MINUTE,
            17 * HOUR,
        ]
        .map(|offset| Ts(AUG_20_2026 + offset));
        let mut kernel = Kernel::create(&loaded.config, loaded.build_sources()?, None)?;
        let mut observed = 0;
        for step in &loaded.tape.steps {
            let at = step.batch.decision_at;
            if at > cuts[4] {
                break;
            }
            let rows = kernel.step(&step.batch, &step.payloads)?;
            if !cuts.contains(&at) {
                continue;
            }
            let originals = original_rows_at(&reference, at)?;
            for original in &originals {
                assert!(
                    rows.iter()
                        .any(|row| row.kind == DurableTransitionKind::PackageEvaluated
                            && row.available_at == at
                            && row.payload == original["payload"]),
                    "original package payload differs at {at:?}"
                );
            }
            let before = (
                kernel.chain().head(),
                kernel.chain().count(),
                canonical_digest(DECISION_SUMMARY_TAG, &kernel.state().build_summary())?,
            );
            observe_completed_cut(&kernel, &loaded, at, &originals)?;
            assert_eq!(
                before,
                (
                    kernel.chain().head(),
                    kernel.chain().count(),
                    canonical_digest(DECISION_SUMMARY_TAG, &kernel.state().build_summary())?
                ),
                "read-only observation cannot change native owners"
            );
            observed += 1;
        }
        assert_eq!(
            observed,
            cuts.len(),
            "all preselected cuts, no success selection"
        );
        Ok(())
    }

    fn original_rows_at(reference: &Value, at: Ts) -> Fallible<Vec<&Value>> {
        let rows = reference["package_trace"]["rows"]
            .as_array()
            .ok_or("original trace rows")?;
        let selected: Vec<_> = rows
            .iter()
            .filter(|row| {
                row["decision_at_us"].as_i64() == Some(at.0)
                    && row["available_at_us"].as_i64() == Some(at.0)
                    && row["payload"]["card_id"].as_str() == Some(ORIGINAL_CARD)
            })
            .collect();
        assert!(
            !selected.is_empty() && selected.len() <= 4,
            "bounded original cut rows at {at:?}"
        );
        Ok(selected)
    }

    fn observe_completed_cut(
        kernel: &Kernel<'_>,
        loaded: &LoadedRun,
        at: Ts,
        originals: &[&Value],
    ) -> Fallible<()> {
        let confirmation = kernel.confirmation();
        assert_eq!(
            (confirmation.queued_rows, confirmation.pending_boundaries),
            (0, 0)
        );
        assert!(
            confirmation.failed.is_none(),
            "no partial native commit observation"
        );
        let books = kernel.capture_books_snapshot(at)?;
        let inputs = kernel.capture_input_snapshot(at)?;
        let saved = books
            .books
            .into_iter()
            .find(|owner| owner.symbol == Symbol::XRP)
            .ok_or("XRP original books")?;
        let input = inputs
            .symbols
            .into_iter()
            .find(|owner| owner.symbol == Symbol::XRP)
            .ok_or("XRP original inputs")?;
        let book = ScenarioBook::restore_snapshot_checked(saved.scenario, at, OWNER_LIMITS)?;
        let card = book
            .read_card(CardId(parse_u64_id(ORIGINAL_CARD)?))?
            .ok_or("original open card")?;
        let lane = saved
            .lanes
            .into_iter()
            .find(|lane| lane.stf == card.card.scenario_tf)
            .ok_or("original card sTF")?;
        let lsm = LsmBook::restore_snapshot_checked(lane.lsm, at, OWNER_LIMITS.max_entries)?;
        let track = lsm
            .read_track(card.card.view_id)
            .ok_or("original native LSM track")?;
        let recorded = input
            .tracks
            .iter()
            .find(|entry| entry.track_id == card.card.track_id)
            .ok_or("original track facts")?;
        let readiness = originals
            .iter()
            .find(|row| row["payload"]["schema"].as_str() == Some("crypto.v3.package_readiness.v1"))
            .ok_or("original readiness receipt")?["payload"]
            .clone();
        let pin = card
            .card
            .pin
            .package
            .as_ref()
            .ok_or("original package pin")?;
        assert_eq!(
            serde_json::to_value(pin)?,
            readiness["package"],
            "original pin exact binding"
        );
        let bundle = kernel.state().package_registry.fetch_pinned(pin)?;
        let entry = bundle
            .ir()
            .entry
            .iter()
            .find(|entry| {
                entry.stage == EntryStage::Scout
                    && card.card.pin.recipe_versions.iter().any(|version| {
                        let recipe = &bundle.ir().recipes[&entry.recipe_id].package;
                        version.recipe_id.0 == recipe.id && version.version == recipe.version
                    })
            })
            .ok_or("original selected SCOUT recipe")?;
        let recipe = RecipeId(bundle.ir().recipes[&entry.recipe_id].package.id.clone());
        let spec = loaded
            .config
            .specs
            .get(&Symbol::XRP)
            .ok_or("original XRP instrument")?;
        let review_allows = card
            .package_review
            .is_some_and(|review| review.allows_entry(card.card, at));
        let original_reason = readiness["readiness"]["inputs"]["reason"]
            .as_str()
            .ok_or("original input reason")?;
        let mut observation = json!({
            "cut_us":at.0, "card_id":ORIGINAL_CARD, "revision":card.card.revision,
            "original_reason":original_reason, "pinned_scout_recipe":recipe, "variant":card.card.variant,
            "phase":track.state.phase, "recorded_track_phase":recorded.phase, "phase_since_us":recorded.phase_since.0,
            "episode_start_us":recorded.episode_start.0, "episode_id":track.state.episode_id,
            "card_pinned_geometry":card.card.pinned_geometry.map(|g| crypto_domain::snapshot::EpisodeGeomSnapshot::capture(&g)),
            "track_geometry":track.state.geom.map(|g| crypto_domain::snapshot::EpisodeGeomSnapshot::capture(&g)),
            "instrument_tick_e8":spec.tick.0.to_string(), "review_allows_entry":review_allows,
            "original_created_by":card.created_by, "native_chain_seq":confirmation.chain_seq,
            "native_chain_head":confirmation.chain_head.to_hex(),
            "scope":"SINKLESS_NATIVE_COMPLETED_PREFIX; NOT_OPERATING_OR_DURABLE_PROOF"
        });
        if !review_allows {
            assert_eq!(original_reason, "PACKAGE_REVIEW_BLOCKED");
            observation["qualification"] = json!("NOT_EVALUATED_BY_NATIVE_REVIEW_GATE");
            observation["context_error_leaf"] = Value::Null;
            return print_observation(&observation);
        }
        match CardContext::from_book(
            &card,
            &track.state,
            TrackFacts {
                phase_since: recorded.phase_since,
                episode_start: recorded.episode_start,
                gapped_episode: recorded.gapped_episode,
            },
            &recipe,
            spec.tick,
        ) {
            Err(error) => {
                assert_eq!(original_reason, "PACKAGE_TRIGGER_INPUTS:NO_GEOMETRY");
                observation["context_error_leaf"] = json!(error.to_string());
                observation["qualification"] = json!("NOT_EVALUATED_BY_NATIVE_CONTEXT_GATE");
            }
            Ok(ctx) => {
                let feed = crypto_runtime::kernel::feed::TriggerSeries::restore_snapshot_checked(
                    input.feed,
                    loaded.config.venue,
                    Symbol::XRP,
                    at,
                    OWNER_LIMITS.max_entries,
                )?;
                let from = Ts(ctx.episode_start.0 - 16 * MINUTE);
                let stf_from = Ts(ctx.episode_start.0
                    - 64 * ctx.stf.fixed_interval().ok_or("original sTF interval")?.0);
                let stf_bars: Vec<_> = loaded.books[&Symbol::XRP]
                    .read_closed(ctx.stf, stf_from, at)
                    .unwrap_or(&[])
                    .iter()
                    .map(|bar| {
                        Ok(TriggerBar {
                            bar: bar.clone(),
                            available_at: bar.close_time()?,
                        })
                    })
                    .collect::<Fallible<_>>()?;
                let m15: Vec<_> = feed.m15.bars.iter().map(|item| item.bar.clone()).collect();
                let events: Vec<_> = input
                    .recent_events
                    .get(input.recent_event_start..)
                    .ok_or("logical event cursor")?
                    .iter()
                    .filter(|event| event.track_id == card.card.track_id)
                    .cloned()
                    .collect();
                let triggered = card.triggered_by.and_then(|key| {
                    events
                        .iter()
                        .rev()
                        .find(|event| event.idempotency_key() == key)
                });
                let stage_inputs = StageInputs {
                    decision_at: at,
                    triggered_by: triggered,
                    level_events: &events,
                    feed: TriggerFeed {
                        m1: FeedSlice {
                            status: feed.m1.status,
                            bars: feed.m1.read_from(from),
                        },
                        m5: FeedSlice {
                            status: feed.m5.status,
                            bars: feed.m5.read_from(from),
                        },
                        m15: FeedSlice {
                            status: feed.m15.status,
                            bars: feed.m15.read_from(from),
                        },
                        stf: FeedSlice {
                            status: if stf_bars.is_empty() {
                                FeedStatus::Missing
                            } else {
                                FeedStatus::Ready
                            },
                            bars: &stf_bars,
                        },
                        atr_15m_f64: compute_wilder_atr(&m15, 14).ok().flatten(),
                    },
                };
                let rules = EntryRules {
                    entry: &loaded.config.policies.entry,
                    lsm: &loaded.config.policies.lsm,
                    card: &loaded.config.policies.scenario,
                };
                let qualification = qualify_stage(&ctx, EntryStage::Scout, &stage_inputs, &rules)?;
                let Qualification::NotQualified(reason) = qualification else {
                    return Err("original no-trigger became qualified".into());
                };
                assert_eq!(
                    original_reason,
                    format!("PACKAGE_TRIGGER_INPUTS:NOT_QUALIFIED:{reason:?}")
                );
                observation["context_error_leaf"] = Value::Null;
                observation["qualification"] = json!(format!("{reason:?}"));
                observation["geometry"] = serde_json::to_value(
                    crypto_domain::snapshot::EpisodeGeomSnapshot::capture(&ctx.geometry),
                )?;
                observation["scout_numeric_inputs"] =
                    scout_numeric_inputs(&ctx, &stage_inputs, &rules)?;
            }
        }
        print_observation(&observation)
    }

    fn scout_numeric_inputs(
        ctx: &CardContext,
        inputs: &StageInputs<'_>,
        rules: &EntryRules<'_>,
    ) -> Fallible<Value> {
        let feed = &inputs.feed;
        let bar = |item: &TriggerBar| -> Value {
            json!({"open_time_us":item.bar.open_time.0,
            "available_at_us":item.available_at.0, "open_e8":item.bar.open.0.to_string(),
            "high_e8":item.bar.high.0.to_string(), "low_e8":item.bar.low.0.to_string(), "close_e8":item.bar.close.0.to_string()})
        };
        let last_m5 = feed.m5.bars.last();
        let last_m1 = feed.m1.bars.last();
        let previous = feed
            .m1
            .bars
            .len()
            .checked_sub(2)
            .map(|index| &feed.m1.bars[index]);
        let window_len = usize::try_from(rules.entry.sweep_reclaim_bars)?;
        let window = &feed.m1.bars[feed.m1.bars.len().saturating_sub(window_len)..];
        let mut window_min = None;
        let mut window_max = None;
        let mut count = 0;
        for item in window {
            if item.bar.close_time()? > ctx.episode_start {
                count += 1;
                window_min = Some(
                    window_min.map_or(item.bar.low, |px: crypto_domain::num::Px| {
                        px.min(item.bar.low)
                    }),
                );
                window_max = Some(
                    window_max.map_or(item.bar.high, |px: crypto_domain::num::Px| {
                        px.max(item.bar.high)
                    }),
                );
            }
        }
        // Observed integer comparands of scout.rs, never an alternate qualifier/decision.
        // qualify_stage above is the actual native result; these raw terms explain it.
        let shape = last_m5.map(|item| {
            let part = match ctx.approach_side() {
                ApproachSide::Above => i128::from(item.bar.close.0) - i128::from(item.bar.low.0),
                ApproachSide::Below => i128::from(item.bar.high.0) - i128::from(item.bar.close.0),
            };
            let span = i128::from(item.bar.high.0) - i128::from(item.bar.low.0);
            (
                part * i128::from(E8),
                i128::from(rules.lsm.shape_k.0) * span,
            )
        });
        Ok(
            json!({"approach_side":ctx.approach_side(), "m1_status":format!("{:?}",feed.m1.status),
            "m5_status":format!("{:?}",feed.m5.status), "m15_status":format!("{:?}",feed.m15.status),
            "latest_m1":last_m1.map(bar), "latest_m5":last_m5.map(bar),
            "m1_previous_close_e8":previous.map(|item|item.bar.close.0.to_string()),
            "m1_sweep_window_bars":window_len, "m1_episode_window_count":count,
            "m1_episode_window_min_e8":window_min.map(|px|px.0.to_string()), "m1_episode_window_max_e8":window_max.map(|px|px.0.to_string()),
            "m1_counts_for_episode":last_m1.map(|item|item.bar.close_time().map(|close|close > ctx.episode_start)).transpose()?,
            "m5_counts_for_episode":last_m5.map(|item|item.bar.close_time().map(|close|close > ctx.episode_start)).transpose()?,
            "m5_shape_k_e8":rules.lsm.shape_k.0.to_string(), "m5_shape_part_times_e8":shape.map(|(part,_)|part.to_string()),
            "m5_shape_k_times_span":shape.map(|(_,span)|span.to_string()),
            "m5_raw_price_comparisons":last_m5.map(|item|match ctx.approach_side() {
                ApproachSide::Above => json!({"low_le_hi":item.bar.low<=ctx.geometry.hi,"close_gt_hi":item.bar.close>ctx.geometry.hi}),
                ApproachSide::Below => json!({"high_ge_lo":item.bar.high>=ctx.geometry.lo,"close_lt_lo":item.bar.close<ctx.geometry.lo}) }),
            "m5_raw_shape_comparison":shape.map(|(part,span)|part>=span),
            "predicate_source":"crypto-scenario/src/trigger/scout.rs::find_bar_reject/find_sweep_reclaim; NATIVE_QUALIFICATION_ABOVE"}),
        )
    }

    fn print_observation(row: &Value) -> Fallible<()> {
        let text = serde_json::to_string(row)?;
        assert!(text.len() <= ROW_BYTES, "existing native-package row fence");
        println!("original_xrp_scout_context {text}");
        Ok(())
    }
}
