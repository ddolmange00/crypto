mod i47_fixture;

use crypto_domain::ids::Digest32;
use crypto_domain::num::{Dur, Rate, Ts, Vol};
use crypto_domain::symbol::Symbol;
use crypto_runtime::replay::context::macro_ctx::{LoadedCalendar, LoadedDaily};
use crypto_runtime::replay::context::{
    AuxContextSnapshotIdentity, ContextSeries, ContextSwitches, CrossVenueContext, FundingPoint,
    MacroContext, OptionsContext, PositioningPoint, TextContext,
};
use crypto_scenario::macro_ctx::{
    DailyObservation, MacroDailySet, MacroEventKind, ScheduledMacroEvent,
};
use crypto_scenario::micro::{AggIdRange, TapeMinute, TradeMinuteStats, TradeRollup1m};
use i47_fixture::{Fallible, temp_root, write};

#[test]
fn actual_series_rows_coverage_order_and_future_inputs_are_bound() -> Fallible<()> {
    let series = ContextSeries {
        trades: (0..2050)
            .map(|at| TradeRollup1m {
                open_time: Ts(at),
                available_at: Ts(at + 1),
                tape: TapeMinute::Complete(TradeMinuteStats {
                    taker_buy: Vol(1),
                    taker_sell: Vol(2),
                    agg_ids: Some(AggIdRange {
                        first: u64::MAX - 1,
                        last: u64::MAX,
                    }),
                }),
            })
            .collect(),
        trade_coverage: vec![(Ts(0), Ts(5000))],
        funding: vec![FundingPoint {
            funding_time: Ts(6000),
            admitted_at: Ts(6001),
            interval: Dur::HOUR,
            rate: Rate(123),
        }],
        funding_coverage: vec![(Ts(0), Ts(10_000))],
        positioning: vec![PositioningPoint {
            snapshot_at: Ts(7000),
            admitted_at: Ts(7001),
            crowd: Rate(10),
            top: Rate(20),
        }],
        ..Default::default()
    };
    let original = series.capture_snapshot_identity()?;
    assert_eq!(original, series.capture_snapshot_identity()?);
    let mut changed = series.clone();
    changed.trade_coverage[0].1 = Ts(4999);
    assert_ne!(original, changed.capture_snapshot_identity()?);
    let mut changed = series.clone();
    changed.trades.swap(1023, 1024);
    assert_ne!(original, changed.capture_snapshot_identity()?);
    let mut changed = series.clone();
    changed.funding[0].rate = Rate(124);
    assert_ne!(
        original,
        changed.capture_snapshot_identity()?,
        "future funding row must remain bound"
    );
    let mut changed = series;
    changed.positioning[0].admitted_at = Ts(7002);
    assert_ne!(original, changed.capture_snapshot_identity()?);
    Ok(())
}

#[test]
fn loaded_macro_mutation_cannot_hide_behind_unchanged_declared_digest() -> Fallible<()> {
    let mut context = MacroContext {
        calendar: Some(LoadedCalendar {
            events: vec![ScheduledMacroEvent {
                release_at: Ts(6000),
                kind: MacroEventKind::Cpi,
                available_at: Ts(1000),
            }],
            coverage: (Ts(0), Ts(10_000)),
            digest: Digest32([7; 32]),
        }),
        daily: Some(LoadedDaily {
            set: MacroDailySet {
                sp500: vec![DailyObservation {
                    day: Ts(0),
                    value: 123,
                    available_at: Ts(7000),
                    segment: 0,
                }],
                ..Default::default()
            },
            digest: Digest32([8; 32]),
        }),
        ..Default::default()
    };
    let original = context.capture_snapshot_identity()?;
    context.calendar.as_mut().ok_or("calendar")?.coverage.1 = Ts(9000);
    assert_ne!(original, context.capture_snapshot_identity()?);
    context.calendar.as_mut().ok_or("calendar")?.coverage.1 = Ts(10_000);
    assert_eq!(original, context.capture_snapshot_identity()?);
    context.daily.as_mut().ok_or("daily")?.set.sp500[0].available_at = Ts(7001);
    assert_eq!(
        context.daily.as_ref().ok_or("daily")?.digest,
        Digest32([8; 32])
    );
    assert_ne!(original, context.capture_snapshot_identity()?);
    Ok(())
}

#[test]
fn loaded_private_contexts_and_fallback_metadata_change_combined_identity() -> Fallible<()> {
    let root = temp_root()?;
    let switches = ContextSwitches::V3_INITIAL;
    let load = || -> Fallible<AuxContextSnapshotIdentity> {
        Ok(AuxContextSnapshotIdentity::capture(
            &MacroContext::default(),
            &TextContext::load(&root.path().join("outbox"), switches, 10_000)?,
            &OptionsContext::load(root.path(), switches, 10_000)?,
            &CrossVenueContext::load(root.path(), switches, 10_000)?,
        )?)
    };
    write(
        root.path(),
        "options/dvol_btc.v1.json",
        r#"{"schema":"crypto.v3.options_dvol.v1","currency":"BTC","rows":[{"at_us":9000,"close_e8":5000000000}]}"#,
    )?;
    write(
        root.path(),
        "cross_venue/premium_btc.v1.json",
        r#"{"schema":"crypto.v3.cross_venue_premium.v1","rows":[{"symbol":"BTC","at_us":9000,"premium_vs_perp_pct_e8":1}]}"#,
    )?;
    let original = load()?;
    let wire = serde_json::to_vec(&original)?;
    assert_eq!(
        original,
        serde_json::from_slice::<AuxContextSnapshotIdentity>(&wire)?
    );
    write(
        root.path(),
        "options/dvol_btc.v1.json",
        r#"{"schema":"crypto.v3.options_dvol.v1","currency":"BTC","rows":[{"at_us":9000,"close_e8":5000000001}]}"#,
    )?;
    let changed = load()?;
    assert_ne!(original.options_context, changed.options_context);
    assert_eq!(original.cross_venue_context, changed.cross_venue_context);
    write(
        root.path(),
        "cross_venue/premium_btc.v1.json",
        r#"{"schema":"crypto.v3.cross_venue_premium.v1","rows":[{"symbol":"BTC","at_us":9000,"premium_vs_perp_pct_e8":2}]}"#,
    )?;
    assert_ne!(changed.cross_venue_context, load()?.cross_venue_context);
    let fallback = |model| {
        serde_json::json!({
        "schema":"crypto.v3.classification_outbox.v1", "instrument_ids":["BTC"],
        "envelope":{"classification":null, "validation_status":"FALLBACK", "fallback_reason":"TIMEOUT",
            "model":model,"prompt_version":"v1","input_hash":"00".repeat(32),
            "generated_at":1,"available_at":2,"expires_at":3}
    }).to_string()
    };
    write(root.path(), "outbox/2026-09.jsonl", &fallback("model-a"))?;
    let first = load()?;
    write(root.path(), "outbox/2026-09.jsonl", &fallback("model-b"))?;
    assert_ne!(first.text_context, load()?.text_context);
    // Enabled, loaded I47 rows are bound independently of the declared artifact digest.
    let mut macro_context = MacroContext::default();
    i47_fixture::seed(root.path())?;
    macro_context.data_axes.sentiment = Some(
        crypto_runtime::replay::context::sentiment_ctx::SentimentContext::load(
            root.path(),
            i47_fixture::END,
        )?,
    );
    let initial = macro_context.capture_snapshot_identity()?;
    macro_context
        .data_axes
        .sentiment
        .as_mut()
        .ok_or("sentiment")?
        .rows
        .push(crypto_scenario::sentiment_ctx::SentimentRow {
            at_us: 1,
            available_at_us: 2,
            value: 10,
        });
    assert_ne!(initial, macro_context.capture_snapshot_identity()?);
    let mut cross = CrossVenueContext::default();
    cross.oi_aggregate = Some(
        crypto_runtime::replay::context::oi_aggregate_ctx::OiAggregateContext::load_for_symbols(
            root.path(),
            i47_fixture::END,
            &[Symbol::BTC],
        )?,
    );
    assert_ne!(
        CrossVenueContext::default().capture_snapshot_identity()?,
        cross.capture_snapshot_identity()?
    );
    Ok(())
}
