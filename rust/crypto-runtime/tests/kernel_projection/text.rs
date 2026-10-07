//! A native assessment's quotes survive the independent 200-row raw presentation tail.
use super::*;
use crypto_domain::num::Dur;
use crypto_runtime::replay::context::TextContext;
use serde_json::{Value, json};
use std::collections::BTreeSet;

fn original_outbox(
    config: &mut crypto_runtime::kernel::KernelConfig,
    root: &std::path::Path,
    cut: Ts,
) -> Fallible<()> {
    let selected = SYNTH_START + HOUR;
    let mut rows = vec![
        json!({"schema":"crypto.v3.classification_outbox.v1","instrument_ids":["BTC","ETH"],
        "envelope":{"classification":{"evidence_quotes":["selected original quote 0","selected original quote 1","selected original quote 2"],"reasoning":"original BTC classification","event_kind":"REGULATORY","direction":"POSITIVE","magnitude":1,"risk":"LOW","horizon":"DAYS","affected":["BTC"],"confidence":90_000_000,"policy_tone":"NOT_STATED"},
        "validation_status":"VALID","fallback_reason":null,"model":"isolated","prompt_version":"v1","input_hash":"1".repeat(64),"generated_at":selected-MINUTE,"available_at":selected-MINUTE,"expires_at":selected+Dur::DAY.0}}),
    ];
    for index in 0..200_i64 {
        let available = selected + MINUTE + index * 10_000;
        rows.push(json!({"schema":"crypto.v3.classification_outbox.v1","instrument_ids":["ETH"],
            "envelope":{"classification":null,"validation_status":"FALLBACK","fallback_reason":"TIMEOUT","model":"isolated","prompt_version":"v1","input_hash":"2".repeat(64),"generated_at":available,"available_at":available,"expires_at":available}}));
    }
    std::fs::write(
        root.join("2024-07.jsonl"),
        rows.iter()
            .map(ToString::to_string)
            .collect::<Vec<_>>()
            .join("\n"),
    )?;
    config.text_ctx = TextContext::load(root, config.policies.context, cut.0)?;
    Ok(())
}

#[test]
fn selected_original_quotes_survive_raw_tail_without_duplicate_keys_or_reassessment() -> Fallible<()>
{
    let mut config = synthetic_config()?;
    let bars = (0..62)
        .map(|index| minute_bar(SYNTH_START + index * MINUTE, 100.0, 101.0, 99.0, 100.5))
        .collect::<Fallible<Vec<_>>>()?;
    let cut = bars.last().ok_or("bar")?.close_time()?;
    let scratch = repo_root().join("pipeline/scratch");
    std::fs::create_dir_all(&scratch)?;
    let outbox = tempfile::Builder::new()
        .prefix("desk-native-quotes-")
        .tempdir_in(scratch)?;
    original_outbox(&mut config, outbox.path(), cut)?;
    let original = config.text_ctx.capture_snapshot_identity()?;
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
    for bar in &bars {
        let step = bar_step(bar)?;
        kernel.step(&step.batch, &step.payloads)?;
    }
    let chain = kernel.chain().head();
    let state = kernel.state().build_summary();
    let before = serde_json::to_vec(
        kernel
            .capture_full_state(cut, snapshot_limits())?
            .sections(),
    )?;
    let projections =
        kernel.build_readmodel_axes(Digest32([7; 32]), ProjectionPolicy::default())?;
    let interpretation = projections
        .iter()
        .find(|axis| axis.axis == "interpretation")
        .ok_or("interpretation")?;
    let rows = &interpretation.rows;
    let kind = |row: &&serde_json::Map<String, Value>, expected: &str| {
        row.get("kind").and_then(Value::as_str) == Some(expected)
    };
    assert_eq!(
        rows.iter()
            .filter(|row| kind(row, "TEXT_CLASSIFICATION"))
            .count(),
        200
    );
    assert!(
        !rows
            .iter()
            .any(|row| row.get("key").and_then(Value::as_str) == Some("raw:text:0"))
    );
    let selected = rows
        .iter()
        .find(|row| kind(row, "TEXT_SELECTED"))
        .ok_or("selected assessment")?;
    assert_eq!(
        selected.get("assessed_at_us").and_then(Value::as_i64),
        Some(SYNTH_START + HOUR)
    );
    assert_eq!(
        selected.get("source_ref").and_then(Value::as_str),
        Some("raw:text:0")
    );
    assert_eq!(
        selected.get("affected_symbols").and_then(Value::as_str),
        Some("BTC")
    );
    assert_eq!(
        selected.get("instrument_ids").and_then(Value::as_str),
        Some("BTC, ETH")
    );
    let quotes = rows
        .iter()
        .filter(|row| kind(row, "TEXT_SELECTED_QUOTE"))
        .collect::<Vec<_>>();
    assert_eq!(quotes.len(), 3);
    for (ordinal, row) in quotes.iter().enumerate() {
        assert_eq!(
            row.get("evidence_quote").and_then(Value::as_str),
            Some(format!("selected original quote {ordinal}").as_str())
        );
        assert_eq!(
            row.get("ordinal").and_then(Value::as_u64),
            Some(ordinal as u64)
        );
        assert_eq!(
            row.get("source_ref").and_then(Value::as_str),
            Some("raw:text:0")
        );
        assert_eq!(
            row.get("assessed_at_us").and_then(Value::as_i64),
            Some(SYNTH_START + HOUR)
        );
    }
    assert_eq!(
        rows.iter()
            .filter_map(|row| row.get("key").and_then(Value::as_str))
            .collect::<BTreeSet<_>>()
            .len(),
        rows.len()
    );
    interpretation.validate(50_000, 8 << 20)?;
    assert_eq!(config.text_ctx.capture_snapshot_identity()?, original);
    assert_eq!(kernel.chain().head(), chain);
    assert_eq!(kernel.state().build_summary(), state);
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
