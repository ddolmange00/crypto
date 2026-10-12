//! Projection reads actual native owners and cannot alter the decision hash or authority.
mod kernel_fixture;
#[path = "kernel_projection/text.rs"]
mod text;
use arrow::array::{Array, Int64Array};
use arrow::ipc::reader::FileReader;
use crypto_domain::ids::Digest32;
use crypto_domain::num::Ts;
use crypto_domain::readmodel::ReadModelState;
use crypto_domain::symbol::Symbol;
use crypto_runtime::kernel::{Kernel, SymbolSource};
use crypto_runtime::projection::ProjectionPolicy;
use crypto_runtime::projection::ProjectionPublisher;
use crypto_runtime::replay::context::ContextSeries;
use crypto_store::ledger::LockOwner;
use crypto_store::readmodel::{ReadModelPolicy, ReadModelWriter};
use crypto_store::retention::{ByteSize, DecimalMilli, FreeSpaceProbe, Preflight};
use kernel_fixture::*;
use std::fs::File;

struct Free;
impl FreeSpaceProbe for Free {
    fn read_available_bytes(&self, _: &std::path::Path) -> std::io::Result<u64> {
        Ok(1 << 40)
    }
}
fn snapshot_limits() -> crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits {
    crypto_runtime::kernel::state::snapshot::CampaignSnapshotLimits {
        max_entries: 4096,
        max_string_bytes: 65536,
        protection: crypto_shadow::protection::ProtectionSnapshotLimits {
            max_pending_minutes: 4096,
            max_line_history: 4096,
            max_filled_versions: 4096,
        },
    }
}

#[test]
fn native_context_assessment_reasons_and_original_stamps_survive_projection() -> Fallible<()> {
    use crypto_domain::bar::Bar;
    use crypto_domain::envelope::Provenance;
    use crypto_domain::num::Dur;
    use crypto_domain::step::{BarrierClosed, BarrierClosedFields, StepBatch, StepBatchFields};
    use crypto_domain::symbol::Venue;
    use crypto_runtime::dump::book::BarBook;
    use crypto_runtime::kernel::event::{
        EnvelopeFacts, EventPayload, StepPayloads, build_envelope,
    };
    use crypto_runtime::perf::campaign::build_spec;
    use crypto_runtime::replay::context::sentiment_ctx::SentimentContext;
    use crypto_scenario::data_axes::AxisUnknownReason;
    use serde_json::{Value, json};
    use std::collections::BTreeSet;

    let scratch = repo_root().join("pipeline/scratch");
    std::fs::create_dir_all(&scratch)?;
    let original = tempfile::Builder::new()
        .prefix("desk-native-assessment-")
        .tempdir_in(scratch)?;
    std::fs::create_dir(original.path().join("sentiment"))?;
    for (source_at, available_at, expected_reason) in [
        (SYNTH_START, SYNTH_START + HOUR - 1, None),
        (
            SYNTH_START - 3 * Dur::DAY.0,
            SYNTH_START - 3 * Dur::DAY.0 + 1,
            Some(AxisUnknownReason::Stale),
        ),
    ] {
        std::fs::write(
            original.path().join("sentiment/fear_greed.v1.json"),
            serde_json::to_vec(&json!({"schema":"crypto.v3.fear_greed.v1","rows":[
                {"at_us":source_at,"available_at_us":available_at,"value":20}
            ]}))?,
        )?;
        let mut config = synthetic_config()?;
        config.specs.insert(
            Symbol::XRP,
            build_spec(Venue::BinanceUm, Symbol::XRP, &config.mmr)?,
        );
        config.policies.context.sentiment = true;
        config.policies.context.liquidity = true;
        config.policies.context.cot = true;
        config.policies.context.oi_aggregate = false;
        config.macro_ctx.data_axes.sentiment = Some(SentimentContext::load(
            original.path(),
            SYNTH_START + 62 * MINUTE,
        )?);
        let original_context = config.macro_ctx.clone();
        let bars = (0..62)
            .map(|index| {
                let mut fields =
                    minute_bar(SYNTH_START + index * MINUTE, 100.0, 101.0, 99.0, 100.5)?
                        .into_fields();
                fields.series_id.symbol = Symbol::XRP;
                Ok(Bar::try_from(fields)?)
            })
            .collect::<Fallible<Vec<_>>>()?;
        let cut = bars.last().ok_or("bar")?.close_time()?;
        let mut book = BarBook::new(Venue::BinanceUm, Symbol::XRP)?;
        for bar in &bars {
            book.apply_minute(bar.clone())?;
        }
        book.materialize_through(cut)?;
        let context = ContextSeries::default();
        let mut kernel = Kernel::create(
            &config,
            vec![SymbolSource {
                symbol: Symbol::XRP,
                book: &book,
                history_start: Ts(SYNTH_START),
                last_close: cut,
                context: &context,
            }],
            None,
        )?;
        for bar in &bars {
            let at = bar.close_time()?;
            let payload = EventPayload::Bar(bar.clone());
            let envelope = build_envelope(
                EnvelopeFacts {
                    venue: Venue::BinanceUm,
                    symbol: Some(Symbol::XRP),
                    source_event_time: None,
                    available_at: at,
                    ingest_seq: None,
                    provenance: Provenance::ADirect,
                },
                &payload,
            )?;
            let mut payloads = StepPayloads::new();
            payloads.insert(envelope.event_id, payload);
            let batch = StepBatch::try_from(StepBatchFields {
                decision_at: at,
                boundary: at,
                events: vec![envelope],
                barrier: BarrierClosed::try_from(BarrierClosedFields {
                    boundary: at,
                    present_mask: BTreeSet::from([Symbol::XRP]),
                    closed_at: at,
                })?,
            })?;
            kernel.step(&batch, &payloads)?;
        }
        let captured = kernel.capture_aux_snapshot(cut)?;
        let input_snapshot = kernel.capture_input_snapshot(cut)?;
        let original_evaluations = input_snapshot.scenario_evaluations.clone();
        assert!(
            !original_evaluations.is_empty(),
            "native book evaluation hook"
        );
        assert!(
            original_evaluations
                .iter()
                .all(|row| row.symbol == Symbol::XRP && row.at < cut),
            "newer minute cuts must not relabel an earlier scenario evaluation"
        );
        assert!(
            original_evaluations.iter().all(|row| {
                row.view_at.is_none()
                    && row.input_issue
                        == Some(crypto_runtime::replay::driver::ScenarioInputIssue::MissingViews)
            }),
            "a missing native ViewSet is not an evaluated empty candidate set"
        );
        let limits = crypto_domain::snapshot::SnapshotLimits {
            max_entries: 16384,
            max_string_bytes: 1 << 20,
        };
        let restored = serde_json::from_slice(&serde_json::to_vec(&input_snapshot)?)?;
        kernel.restore_input_snapshot_checked(restored, cut, limits)?;
        assert_eq!(
            kernel.capture_input_snapshot(cut)?.scenario_evaluations,
            original_evaluations
        );
        let mut invalid = input_snapshot.clone();
        invalid.scenario_evaluations[0].at = Ts(cut.0 + 1);
        assert!(
            kernel
                .restore_input_snapshot_checked(invalid, cut, limits)
                .is_err()
        );
        assert_eq!(
            kernel.capture_input_snapshot(cut)?.scenario_evaluations,
            original_evaluations
        );
        let mut legacy = serde_json::to_value(&input_snapshot)?;
        legacy
            .as_object_mut()
            .ok_or("snapshot")?
            .remove("scenario_evaluations");
        let legacy: crypto_runtime::kernel::input_snapshot::KernelInputSnapshot =
            serde_json::from_value(legacy)?;
        assert!(
            legacy.scenario_evaluations.is_empty(),
            "old artifact has unknown candidate evidence"
        );
        let axes = kernel.build_readmodel_axes(Digest32([7; 32]), ProjectionPolicy::default())?;
        let reasons = axes
            .iter()
            .find(|axis| axis.axis == "whynot")
            .ok_or("why not")?;
        for evaluation in &original_evaluations {
            assert!(
                reasons
                    .rows
                    .iter()
                    .any(|row| row["kind"] == "SCENARIO_EVALUATION"
                        && row["at_us"] == evaluation.at.0
                        && row["symbol"] == "XRP"
                        && row["evaluation_state"] == "INPUTS_UNAVAILABLE"
                        && row["issue"] == "MissingViews")
            );
        }
        let evaluated = captured.symbols[0]
            .evaluated_context
            .as_ref()
            .ok_or("actual native assessment")?;
        let frame = evaluated
            .data_axes
            .package_evidence
            .ok_or("original provider frame")?;
        assert_eq!(evaluated.assessed_at, Ts(SYNTH_START + HOUR));
        assert_eq!(frame.assessed_at, evaluated.assessed_at);
        assert_eq!(frame.sentiment.unknown_reason, expected_reason);
        assert_eq!(
            frame.cot.unknown_reason,
            Some(AxisUnknownReason::StructuralMissing)
        );
        assert_eq!(
            frame.liquidity.unknown_reason,
            Some(AxisUnknownReason::Missing)
        );
        assert_eq!(
            frame.oi_aggregate.unknown_reason,
            Some(AxisUnknownReason::Disabled)
        );
        let before = serde_json::to_vec(
            kernel
                .capture_full_state(cut, snapshot_limits())?
                .sections(),
        )?;
        let projections =
            kernel.build_readmodel_axes(Digest32([7; 32]), ProjectionPolicy::default())?;
        let rows = &projections
            .iter()
            .find(|axis| axis.axis == "interpretation")
            .ok_or("interpretation")?
            .rows;
        let row = |kind: &str| {
            rows.iter()
                .find(|row| {
                    row.get("key").and_then(Value::as_str)
                        == Some(format!("XRP:evaluated:{kind}").as_str())
                })
                .ok_or("assessment row")
        };
        for (kind, reason) in [
            ("COT", "STRUCTURAL_MISSING"),
            ("STABLECOIN_LIQUIDITY", "MISSING"),
            ("OI_AGGREGATE", "DISABLED"),
        ] {
            let value = row(kind)?;
            assert_eq!(value.get("status").and_then(Value::as_str), Some("MISSING"));
            assert_eq!(value.get("reason").and_then(Value::as_str), Some(reason));
            assert_eq!(
                value.get("assessed_at_us").and_then(Value::as_i64),
                Some(SYNTH_START + HOUR)
            );
            assert_eq!(
                value.get("evidence_fed").and_then(Value::as_bool),
                Some(true)
            );
            assert!(value.get("value_e8").is_none_or(Value::is_null));
        }
        let sentiment = row("SENTIMENT")?;
        assert_eq!(
            sentiment.get("source_ref").and_then(Value::as_str),
            Some("sentiment/fear_greed.v1.json")
        );
        assert_eq!(
            sentiment.get("source_at_us").and_then(Value::as_i64),
            Some(source_at)
        );
        assert_eq!(
            sentiment.get("available_at_us").and_then(Value::as_i64),
            Some(available_at)
        );
        assert_eq!(
            sentiment.get("expires_at_us").and_then(Value::as_i64),
            Some(source_at + 2 * Dur::DAY.0 + 1)
        );
        if expected_reason.is_some() {
            assert_eq!(
                sentiment.get("status").and_then(Value::as_str),
                Some("MISSING")
            );
            assert_eq!(
                sentiment.get("reason").and_then(Value::as_str),
                Some("STALE")
            );
            assert!(sentiment.get("value_e8").is_none_or(Value::is_null));
        } else {
            assert_eq!(
                sentiment.get("status").and_then(Value::as_str),
                Some("ASSESSED")
            );
            assert!(sentiment.get("reason").is_none_or(Value::is_null));
            assert_eq!(
                sentiment.get("value_e8").and_then(Value::as_str),
                Some("2000000000")
            );
            assert_eq!(
                sentiment.get("direction").and_then(Value::as_str),
                Some("SupportsLong")
            );
            assert_eq!(
                frame.sentiment.reading.map(|r| r.value_e8),
                Some(2_000_000_000)
            );
        }
        assert_eq!(config.macro_ctx, original_context);
        assert_eq!(
            serde_json::to_vec(
                kernel
                    .capture_full_state(cut, snapshot_limits())?
                    .sections()
            )?,
            before
        );
    }
    Ok(())
}

#[test]
fn original_daily_projection_requires_both_publication_and_economic_day_at_cut() -> Fallible<()> {
    use crypto_runtime::replay::context::macro_ctx::LoadedDaily;
    use crypto_scenario::macro_ctx::{DailyObservation, MacroDailySet};

    let mut config = synthetic_config()?;
    let bars = vec![minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.5)?];
    let cut = bars[0].close_time()?;
    config.macro_ctx.daily = Some(LoadedDaily {
        set: MacroDailySet {
            sp500: vec![
                DailyObservation {
                    day: Ts(cut.0 - 2),
                    value: 123,
                    available_at: Ts(cut.0 - 2),
                    segment: 0,
                },
                DailyObservation {
                    day: Ts(cut.0 + 1),
                    value: 999,
                    available_at: Ts(cut.0 - 1),
                    segment: 0,
                },
            ],
            vix: vec![DailyObservation {
                day: cut,
                value: 888,
                available_at: Ts(cut.0 + 1),
                segment: 0,
            }],
            ..Default::default()
        },
        digest: Digest32([8; 32]),
    });
    let original = config.macro_ctx.clone();
    let book = synthetic_book(&bars)?;
    let context = ContextSeries::default();
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: cut,
            context: &context,
        }],
        None,
    )?;
    let step = bar_step(&bars[0])?;
    kernel.step(&step.batch, &step.payloads)?;
    let chain = kernel.chain().head();
    let state = kernel.state().build_summary();
    let projections =
        kernel.build_readmodel_axes(Digest32([7; 32]), ProjectionPolicy::default())?;
    let daily = projections
        .iter()
        .find(|axis| axis.axis == "interpretation")
        .ok_or("interpretation")?
        .rows
        .iter()
        .filter(|row| row.get("kind").and_then(serde_json::Value::as_str) == Some("MACRO_DAILY"))
        .collect::<Vec<_>>();
    assert_eq!(daily.len(), 1);
    assert_eq!(
        daily[0].get("value_e8").and_then(serde_json::Value::as_str),
        Some("123")
    );
    assert_eq!(
        daily[0]
            .get("source_at_us")
            .and_then(serde_json::Value::as_i64),
        Some(cut.0 - 2)
    );
    assert_eq!(
        daily[0]
            .get("available_at_us")
            .and_then(serde_json::Value::as_i64),
        Some(cut.0 - 2)
    );
    assert_eq!(config.macro_ctx, original);
    assert_eq!(kernel.chain().head(), chain);
    assert_eq!(kernel.state().build_summary(), state);
    Ok(())
}

#[test]
fn actual_kernel_bars_and_authority_project_without_mutating_native_owners() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = vec![
        minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.5)?,
        minute_bar(SYNTH_START + MINUTE, 900.0, 901.0, 899.0, 900.5)?,
    ];
    let book = synthetic_book(&bars)?;
    let context = ContextSeries::default();
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: Ts(SYNTH_START),
            context: &context,
        }],
        None,
    )?;
    let step = bar_step(&bars[0])?;
    kernel.step(&step.batch, &step.payloads)?;
    let chain = kernel.chain().head();
    let state = kernel.state().build_summary();
    let projections =
        kernel.build_readmodel_axes(Digest32([7; 32]), ProjectionPolicy::default())?;
    assert_eq!(projections.len(), 12);
    let assets = projections
        .iter()
        .find(|axis| axis.axis == "assets")
        .ok_or("assets")?;
    let actual = assets
        .rows
        .iter()
        .find(|row| row.get("kind").and_then(serde_json::Value::as_str) == Some("BAR"))
        .ok_or("real bar")?;
    let summary = assets
        .rows
        .iter()
        .find(|row| row.get("kind").and_then(serde_json::Value::as_str) == Some("SUMMARY"))
        .ok_or("summary")?;
    assert_eq!(
        summary.get("price_e8").and_then(serde_json::Value::as_str),
        Some(bars[0].close.0.to_string().as_str())
    );
    assert_eq!(
        summary
            .get("price_basis")
            .and_then(serde_json::Value::as_str),
        Some("LAST_1M_CLOSE")
    );
    assert_eq!(
        summary
            .get("price_as_of_us")
            .and_then(serde_json::Value::as_i64),
        Some(bars[0].close_time()?.0)
    );
    assert_eq!(
        summary
            .get("last_close_us")
            .and_then(serde_json::Value::as_i64),
        Some(bars[0].close_time()?.0)
    );
    assert!(!assets.rows.iter().any(|row| {
        row.get("open_time_us").and_then(serde_json::Value::as_i64) == Some(bars[1].open_time.0)
    }));
    assert_eq!(
        actual.get("close_e8").and_then(serde_json::Value::as_str),
        Some(bars[0].close.0.to_string().as_str())
    );
    assert_eq!(
        actual.get("tf").and_then(serde_json::Value::as_str),
        Some("M1")
    );
    assert_eq!(
        actual
            .get("last_close_us")
            .and_then(serde_json::Value::as_i64),
        Some(bars[0].close_time()?.0)
    );
    assert!(!assets.rows.iter().any(|row| {
        matches!(
            row.get("tf").and_then(serde_json::Value::as_str),
            Some("M5" | "M15")
        )
    }));
    let health = projections
        .iter()
        .find(|axis| axis.axis == "health")
        .ok_or("health")?;
    assert!(health.rows.iter().any(|row| {
        row.get("authority_mode")
            .and_then(serde_json::Value::as_str)
            == Some("Entries")
    }));
    let map = projections
        .iter()
        .find(|axis| axis.axis == "map")
        .ok_or("map")?;
    // No lane has closed yet: each configured sTF says so instead of lending a trend.
    for tf in ["H1", "H4"] {
        let key = format!("BTC:{tf}:TREND");
        let row = map
            .rows
            .iter()
            .find(|row| row.get("key").and_then(serde_json::Value::as_str) == Some(key.as_str()))
            .ok_or("lane trend row")?;
        assert_eq!(
            row.get("kind").and_then(serde_json::Value::as_str),
            Some("TREND")
        );
        assert_eq!(
            row.get("status").and_then(serde_json::Value::as_str),
            Some("MISSING")
        );
        assert!(row.get("direction").is_none_or(serde_json::Value::is_null));
    }
    let interpretation = projections
        .iter()
        .find(|axis| axis.axis == "interpretation")
        .ok_or("interpretation")?;
    assert_eq!(interpretation.state, ReadModelState::Unsupported);
    assert_eq!(
        interpretation.reason_codes,
        vec!["NO_MATERIALIZED_INTERPRETATION_AVAILABLE_AT_CUT"]
    );
    for projection in &projections {
        projection.validate(50_000, 8 << 20)?;
    }
    assert_eq!(kernel.chain().head(), chain);
    assert_eq!(kernel.state().build_summary(), state);

    let step = bar_step(&bars[1])?;
    kernel.step(&step.batch, &step.payloads)?;
    let next = kernel.build_readmodel_axes(Digest32([7; 32]), ProjectionPolicy::default())?;
    let summary = next
        .iter()
        .find(|axis| axis.axis == "assets")
        .and_then(|axis| {
            axis.rows
                .iter()
                .find(|row| row.get("kind").and_then(serde_json::Value::as_str) == Some("SUMMARY"))
        })
        .ok_or("next summary")?;
    assert_eq!(
        summary.get("price_e8").and_then(serde_json::Value::as_str),
        Some(bars[1].close.0.to_string().as_str())
    );
    Ok(())
}

#[test]
fn admitted_lower_tf_bars_keep_native_ohlcv_and_each_chart_budget() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = (0..16)
        .map(|index| {
            if index == 15 {
                minute_bar(SYNTH_START + index * MINUTE, 900.0, 901.0, 899.0, 900.5)
            } else {
                minute_bar(SYNTH_START + index * MINUTE, 100.0, 101.0, 99.0, 100.5)
            }
        })
        .collect::<Fallible<Vec<_>>>()?;
    let book = synthetic_book(&bars)?;
    let context = ContextSeries::default();
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars[15].close_time()?,
            context: &context,
        }],
        None,
    )?;
    for bar in &bars[..15] {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let cut = bars[14].close_time()?;
    let chain = kernel.chain().head();
    let state = kernel.state().build_summary();
    let projections = kernel.build_readmodel_axes(
        Digest32([7; 32]),
        ProjectionPolicy {
            chart_bars_per_tf: 2,
            ..ProjectionPolicy::default()
        },
    )?;
    let assets = projections
        .iter()
        .find(|axis| axis.axis == "assets")
        .ok_or("assets")?;
    for (tf, indices, volume) in [
        ("M1", vec![13, 14], "100000000"),
        ("M5", vec![5, 10], "500000000"),
        ("M15", vec![0], "1500000000"),
    ] {
        let actual = assets
            .rows
            .iter()
            .filter(|row| {
                row.get("kind").and_then(serde_json::Value::as_str) == Some("BAR")
                    && row.get("tf").and_then(serde_json::Value::as_str) == Some(tf)
            })
            .collect::<Vec<_>>();
        assert_eq!(
            actual
                .iter()
                .map(|row| row.get("open_time_us").and_then(serde_json::Value::as_i64))
                .collect::<Vec<_>>(),
            indices
                .iter()
                .map(|index| Some(SYNTH_START + index * MINUTE))
                .collect::<Vec<_>>(),
            "{tf} must use the retained native series within its chart budget"
        );
        for row in actual {
            for (field, expected) in [
                ("open_e8", "10000000000"),
                ("high_e8", "10100000000"),
                ("low_e8", "9900000000"),
                ("close_e8", "10050000000"),
                ("volume_e8", volume),
                ("status", "FINALIZED"),
            ] {
                assert_eq!(
                    row.get(field).and_then(serde_json::Value::as_str),
                    Some(expected)
                );
            }
            assert!(
                row.get("last_close_us")
                    .and_then(serde_json::Value::as_i64)
                    .is_some_and(|close| close <= cut.0)
            );
        }
    }
    assert!(!assets.rows.iter().any(|row| {
        row.get("open_time_us").and_then(serde_json::Value::as_i64) == Some(bars[15].open_time.0)
    }));
    for projection in &projections {
        projection.validate(50_000, 8 << 20)?;
    }
    assert_eq!(kernel.chain().head(), chain);
    assert_eq!(kernel.state().build_summary(), state);
    Ok(())
}

#[test]
fn retained_campaign_accounting_and_history_are_exact_and_do_not_invent_fills() -> Fallible<()> {
    let config = synthetic_config()?;
    let bars = vec![minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.5)?];
    let book = synthetic_book(&bars)?;
    let context = ContextSeries::default();
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars[0].close_time()?,
            context: &context,
        }],
        None,
    )?;
    let step = bar_step(&bars[0])?;
    kernel.step(&step.batch, &step.payloads)?;
    let mut state = long_campaign_state(
        &config,
        &LongCampaign {
            entry: 100.0,
            qty: 100_000_000,
            e_rt: 98.0,
            s_close: Some(99.0),
            first_minute: SYNTH_START,
        },
    )?;
    let cut = bars[0].close_time()?;
    state.last_decision_at = Some(cut);
    let campaign = state.campaigns.get(&CAMPAIGN).ok_or("campaign")?;
    let original_card = serde_json::to_value(&campaign.card)?;
    let net = campaign.ledger.compute_wallet_delta()?.0.to_string();
    let fees = campaign.ledger.fees_paid().0.to_string();
    let layer_at = campaign
        .ledger
        .layer_books()
        .next()
        .ok_or("layer")?
        .last_filled_at
        .0;
    kernel.restore_state(
        state,
        crypto_runtime::chain::HashChain::genesis(&config.run_key),
        Some(cut),
    );
    let before = kernel.state().build_summary();
    let chain = kernel.chain().head();
    let projections =
        kernel.build_readmodel_axes(Digest32([8; 32]), ProjectionPolicy::default())?;
    let axis = projections
        .iter()
        .find(|v| v.axis == "campaigns")
        .ok_or("campaigns")?;
    let summary = axis
        .rows
        .iter()
        .find(|r| r.get("kind").and_then(serde_json::Value::as_str) == Some("SUMMARY"))
        .ok_or("summary")?;
    assert_eq!(
        summary.get("net_e16").and_then(serde_json::Value::as_str),
        Some(net.as_str())
    );
    assert_eq!(
        summary.get("fees_e16").and_then(serde_json::Value::as_str),
        Some(fees.as_str())
    );
    assert_eq!(
        summary
            .get("realtime_stop_e8")
            .and_then(serde_json::Value::as_str),
        Some("9800000000")
    );
    assert_eq!(
        summary
            .get("close_stop_e8")
            .and_then(serde_json::Value::as_str),
        Some("9900000000")
    );
    let layer = axis
        .rows
        .iter()
        .find(|r| r.get("kind").and_then(serde_json::Value::as_str) == Some("LAYER"))
        .ok_or("layer row")?;
    assert_eq!(
        layer.get("event_at_us").and_then(serde_json::Value::as_i64),
        Some(layer_at)
    );
    assert_eq!(
        layer.get("event").and_then(serde_json::Value::as_str),
        Some("LAYER_CUMULATIVE")
    );
    assert!(
        !axis
            .rows
            .iter()
            .any(|r| r.get("kind").and_then(serde_json::Value::as_str) == Some("FILL"))
    );
    let cards = projections
        .iter()
        .find(|v| v.axis == "cardbook")
        .ok_or("cardbook")?;
    let entry_plan = cards
        .rows
        .iter()
        .find(|r| r.get("kind").and_then(serde_json::Value::as_str) == Some("ENTRY_PLAN"))
        .ok_or("retained entry plan")?;
    // The original fixture card starts at 2024-07-01T00:00Z on the H1 grid and
    // expires at its 24th following H1 close: 2024-07-02T00:00Z.
    assert_eq!(
        entry_plan.get("tf").and_then(serde_json::Value::as_str),
        Some("H1")
    );
    assert_eq!(
        entry_plan
            .get("created_at_us")
            .and_then(serde_json::Value::as_i64),
        Some(1_719_792_000_000_000)
    );
    assert_eq!(
        entry_plan
            .get("ttl_bars")
            .and_then(serde_json::Value::as_u64),
        Some(24)
    );
    assert_eq!(
        entry_plan
            .get("ttl_deadline_us")
            .and_then(serde_json::Value::as_i64),
        Some(1_719_878_400_000_000)
    );
    assert_eq!(
        entry_plan.get("reason").and_then(serde_json::Value::as_str),
        Some(
            "ORIGINAL_BOOK_CONTEXT_NOT_RETAINED_IN_CAMPAIGN_OWNER:STAGE_ANCHORS,GATE_COST,TRIGGER_EVENT,REVIEW_ATOMS"
        )
    );
    let entry_stage = cards
        .rows
        .iter()
        .find(|r| r.get("kind").and_then(serde_json::Value::as_str) == Some("ENTRY_STAGE"))
        .ok_or("retained entry stage")?;
    assert_eq!(
        entry_stage
            .get("reason")
            .and_then(serde_json::Value::as_str),
        Some("ORIGINAL_STAGE_ANCHOR_NOT_RETAINED_IN_CAMPAIGN_OWNER")
    );
    for field in ["anchor_kind", "entry_e8", "lo_e8", "hi_e8"] {
        assert!(
            entry_stage
                .get(field)
                .is_none_or(serde_json::Value::is_null)
        );
    }
    for projection in &projections {
        projection.validate(50_000, 8 << 20)?;
    }
    assert_eq!(kernel.state().build_summary(), before);
    assert_eq!(kernel.chain().head(), chain);
    assert_eq!(
        serde_json::to_value(
            &kernel
                .state()
                .campaigns
                .get(&CAMPAIGN)
                .ok_or("campaign")?
                .card
        )?,
        original_card
    );
    Ok(())
}

#[test]
fn actual_heartbeat_advances_health_only_and_backward_observation_preserves_last_generation()
-> Fallible<()> {
    let config = synthetic_config()?;
    let bars = vec![minute_bar(SYNTH_START, 100.0, 101.0, 99.0, 100.5)?];
    let book = synthetic_book(&bars)?;
    let context = ContextSeries::default();
    let mut kernel = Kernel::create(
        &config,
        vec![SymbolSource {
            symbol: Symbol::BTC,
            book: &book,
            history_start: Ts(SYNTH_START),
            last_close: bars[0].close_time()?,
            context: &context,
        }],
        None,
    )?;
    let step = bar_step(&bars[0])?;
    kernel.step(&step.batch, &step.payloads)?;
    let cut = bars[0].close_time()?;
    let before = serde_json::to_vec(
        kernel
            .capture_full_state(cut, snapshot_limits())?
            .sections(),
    )?;
    let dir = tempfile::tempdir()?;
    let writer = ReadModelWriter::open(
        dir.path(),
        ReadModelPolicy::default(),
        Preflight {
            min_free: ByteSize(1024),
            write_multiplier: DecimalMilli(1500),
        },
        Box::new(Free),
        LockOwner::current("native-heartbeat-test"),
    )?;
    let mut publisher =
        ProjectionPublisher::new(writer, Digest32([9; 32]), ProjectionPolicy::default())?;
    publisher.publish_at(&kernel, cut)?;
    let first_path = dir.path().join("health/gen-1.arrow");
    let first = FileReader::try_new(File::open(&first_path)?, None)?.schema();
    let observation = Ts(cut.0 + 15_000_000);
    publisher.publish_at(&kernel, observation)?;
    let second_path = dir.path().join("health/gen-2.arrow");
    let second_bytes = std::fs::read(&second_path)?;
    let mut reader = FileReader::try_new(File::open(&second_path)?, None)?;
    for key in ["as_of_us", "ledger_ref", "policy_fingerprint"] {
        assert_eq!(
            reader.schema().metadata().get(key),
            first.metadata().get(key)
        );
    }
    let batch = reader.next().ok_or("health batch")??;
    let heartbeat = batch
        .column_by_name("heartbeat_us")
        .ok_or("heartbeat")?
        .as_any()
        .downcast_ref::<Int64Array>()
        .ok_or("heartbeat primitive")?;
    assert!(!heartbeat.is_null(0));
    assert_eq!(heartbeat.value(0), observation.0);
    assert!(
        publisher
            .publish_at(&kernel, Ts(observation.0 - 1))
            .is_err()
    );
    assert!(!dir.path().join("health/gen-3.arrow").exists());
    assert!(dir.path().join("assets/gen-1.arrow").exists());
    assert!(!dir.path().join("assets/gen-2.arrow").exists());
    assert_eq!(std::fs::read(second_path)?, second_bytes);
    assert_eq!(
        serde_json::to_vec(
            kernel
                .capture_full_state(cut, snapshot_limits())?
                .sections()
        )?,
        before
    );
    Ok(())
}
