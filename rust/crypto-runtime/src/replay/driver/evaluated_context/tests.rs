//! Isolated native reader/step/cache/recovery contracts, without runtime or operational stores.
use super::snapshot::EvaluatedContextSnapshot;
use super::*;
use crate::dump::{DumpError, book::BarBook};
use crate::kernel::KernelPolicies;
use crate::replay::context::macro_ctx::{LoadedDaily, LoadedSurprise};
use crate::replay::context::{
    ContextSeries, CrossVenueContext, MacroContext, OptionsContext, TextContext,
};
use crate::replay::driver::{BookContext, ReplaySettings, ReplaySink, ScenarioDriver};
use crate::replay::lines::{ErrorLine, FunnelLine, RevisionLine};
use crypto_domain::num::{E8, Money, Px};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::liquidation::{LiqBucket, LiqMapPolicy};
use crypto_scenario::book::NoPackages;
use crypto_scenario::data_axes::{AxisDirection, AxisReading};
use crypto_scenario::macro_ctx::{
    DailyObservation, MacroDailySet, MacroEventKind, SurpriseDirection, SurpriseRow,
};
use crypto_store::checkpoint::{CheckpointLimits, read_checkpoint, write_checkpoint};
use serde_json::json;
use std::path::Path;

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const CUT: Ts = Ts(1_719_792_000_000_000);

#[derive(Default)]
struct Quiet {
    fail_error: bool,
}
impl ReplaySink for Quiet {
    fn write_package_decision(
        &mut self,
        _: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError> {
        Ok(())
    }
    fn write_package_review(
        &mut self,
        _: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError> {
        Ok(())
    }
    fn write_revision(&mut self, _: &RevisionLine) -> Result<(), DumpError> {
        Ok(())
    }
    fn write_funnel(&mut self, _: &FunnelLine) -> Result<(), DumpError> {
        Ok(())
    }
    fn write_error(&mut self, _: &ErrorLine) -> Result<(), DumpError> {
        if self.fail_error {
            Err(DumpError::History(
                "isolated diagnostic sink refusal".into(),
            ))
        } else {
            Ok(())
        }
    }
    fn record_step(&mut self, _: u64, _: Option<u64>) {}
}

fn codec() -> CheckpointLimits {
    CheckpointLimits {
        max_file_bytes: 8 << 20,
        max_frame_bytes: 1 << 20,
        max_frame_uncompressed_bytes: 1 << 20,
        max_tokens: 100_000,
        max_text_bytes: 1 << 20,
        max_scalar_bytes: 4096,
        max_depth: 64,
        frame_rows: 256,
        frame_text_bytes: 4096,
    }
}
fn write_doc(root: &Path, relative: &str, document: serde_json::Value) -> Fallible<()> {
    let path = root.join(relative);
    std::fs::create_dir_all(path.parent().ok_or("fixture directory")?)?;
    std::fs::write(path, serde_json::to_vec(&document)?)?;
    Ok(())
}
fn text_row(available: Ts, fallback: bool, magnitude: i32, hash: &str) -> serde_json::Value {
    json!({"schema":"crypto.v3.classification_outbox.v1", "instrument_ids":["BTC"],
        "envelope":{"classification": if fallback { serde_json::Value::Null } else {
            json!({"evidence_quotes":[],"reasoning":"", "event_kind":"REGULATORY",
                "direction":"POSITIVE","magnitude":magnitude,"risk":"MEDIUM",
                "horizon":"DAYS","affected":["BTC"],"confidence":90_000_000,"policy_tone":"NOT_STATED"})
        }, "validation_status":if fallback {"FALLBACK"} else {"VALID"},
        "fallback_reason":if fallback {json!("TIMEOUT")} else {serde_json::Value::Null},
        "model":"fixture", "prompt_version":"v1", "input_hash":hash,
        "generated_at":available, "available_at":available,
        "expires_at":if fallback { available } else { Ts(CUT.0 + Dur::HOUR.0) }}})
}
fn original_text(root: &Path, policies: &KernelPolicies) -> Fallible<TextContext> {
    std::fs::create_dir_all(root)?;
    let rows = [
        text_row(Ts(CUT.0 - Dur::MINUTE.0), false, 2, &"1".repeat(64)),
        text_row(Ts(CUT.0 + 10_000), true, 0, &"2".repeat(64)),
        text_row(Ts(CUT.0 + Dur::MINUTE.0), false, 0, &"3".repeat(64)),
    ];
    std::fs::write(
        root.join("2024-07.jsonl"),
        rows.iter()
            .map(ToString::to_string)
            .collect::<Vec<_>>()
            .join("\n"),
    )?;
    Ok(TextContext::load(
        root,
        policies.context,
        CUT.0 + Dur::HOUR.0,
    )?)
}
fn original_macro() -> MacroContext {
    let observations = |value| {
        (0..200)
            .map(|i| DailyObservation {
                day: Ts(CUT.0 - (200 - i) * Dur::DAY.0),
                value,
                available_at: Ts(CUT.0 - (200 - i) * Dur::DAY.0 + Dur::HOUR.0),
                segment: 0,
            })
            .collect()
    };
    MacroContext {
        daily: Some(LoadedDaily {
            set: MacroDailySet {
                sp500: observations(5000 * E8),
                vix: observations(15 * E8),
                ust10y: observations(4 * E8),
                dollar: observations(100 * E8),
            },
            digest: Digest32([1; 32]),
        }),
        surprise: Some(LoadedSurprise {
            rows: vec![SurpriseRow {
                kind: MacroEventKind::Nfp,
                release_at: Ts(CUT.0 - Dur::MINUTE.0),
                direction: SurpriseDirection::Mixed,
                z_e8: -E8,
            }],
            digest: Digest32([2; 32]),
        }),
        ..MacroContext::default()
    }
}
fn original_options(root: &Path, policies: &KernelPolicies) -> Fallible<OptionsContext> {
    let rows: Vec<_> = (0..720)
        .map(|i| {
            json!({"at_us":CUT.0 - (720 - i) * Dur::HOUR.0,
        "close_e8":50 * E8})
        })
        .collect();
    write_doc(
        root,
        "options/dvol_btc.v1.json",
        json!({"schema":"crypto.v3.options_dvol.v1",
        "currency":"BTC","rows":rows}),
    )?;
    write_doc(
        root,
        "options/gamma_btc.v1.json",
        json!({"schema":"crypto.v3.options_gamma.v1", "rows":[{
        "snapshot_at_us":CUT.0-10_000,"currency":"BTC","spot_e8":100*E8,"gex_total_e8":-12*E8,
        "gamma_notional_total_e8":12*E8,"sign_convention":"dealer_long_call_short_put",
        "call_wall_e8":110*E8,"put_wall_e8":null,"walls":[]}]}),
    )?;
    Ok(OptionsContext::load(
        root,
        policies.context,
        CUT.0 + Dur::HOUR.0,
    )?)
}
fn original_cross(root: &Path, policies: &KernelPolicies) -> Fallible<CrossVenueContext> {
    write_doc(
        root,
        "cross_venue/premium_btc.v1.json",
        json!({"schema":"crypto.v3.cross_venue_premium.v1",
        "rows":[{"symbol":"BTC","at_us":CUT.0-10_000,"coinbase_price_e8":100*E8,
        "binance_spot_price_e8":100*E8,"binance_perp_price_e8":100*E8,
        "premium_vs_spot_pct_e8":0,"premium_vs_perp_pct_e8":10_000_000}]}),
    )?;
    Ok(CrossVenueContext::load(
        root,
        policies.context,
        CUT.0 + Dur::HOUR.0,
    )?)
}

#[test]
fn native_evaluated_cache_preserves_original_text_selection_failure_age_and_cold_artifact()
-> Fallible<()> {
    let root = tempfile::tempdir()?;
    let mut policies = KernelPolicies::v3_initial();
    policies.context.liquidation = false;
    let macro_ctx = original_macro();
    let text_ctx = original_text(&root.path().join("text"), &policies)?;
    let options_ctx = original_options(root.path(), &policies)?;
    let cross_ctx = original_cross(root.path(), &policies)?;
    let book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    let context = ContextSeries::default();
    let settings = ReplaySettings {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        tick: Px(1),
        map: &policies.map,
        lsm: &policies.lsm,
        trend: &policies.trend,
        scenario: &policies.scenario,
        stfs: &[Tf::H1],
        history_start: CUT,
        trend_bars: 1500,
        config_hash: Digest32([0; 32]),
        context: &context,
        switches: policies.context,
        macro_ctx: &macro_ctx,
        text_ctx: &text_ctx,
        options_ctx: &options_ctx,
        cross_venue_ctx: &cross_ctx,
    };
    let mut native = ScenarioDriver::create(&book, settings, CUT, &[])?;
    let ctx = BookContext {
        campaigns: &[],
        fills: &[],
        btc: &[],
        packages: &NoPackages,
        late: false,
    };
    assert!(native.last_evaluated_context().is_none());
    assert!(
        native
            .step_book(CUT, vec![], &ctx, &mut Quiet::default())?
            .is_some()
    );
    let first = native.last_evaluated_context().ok_or("first evaluation")?;
    assert_eq!(first.assessed_at, CUT);
    assert!(
        first.evidence_fed
            && first.macro_regime.is_some()
            && first.macro_surprise.is_some()
            && first.vol_regime.is_some()
            && first.gamma.is_some()
            && first.cross_venue.is_some()
    );
    assert_eq!(first.text.as_ref().ok_or("original text")?.row_index, 0);
    let second = Ts(CUT.0 + Dur::MINUTE.0);
    assert!(
        native
            .step_book(second, vec![], &ctx, &mut Quiet::default())?
            .is_some()
    );
    let confirmed = native
        .last_evaluated_context()
        .ok_or("second evaluation")?
        .clone();
    assert_eq!(
        confirmed
            .text
            .as_ref()
            .ok_or("selected zero magnitude")?
            .row_index,
        2
    );
    assert_eq!(
        native
            .evaluated_text_envelope()
            .ok_or("selected envelope")?
            .classification
            .as_ref()
            .ok_or("original classification")?
            .magnitude,
        0
    );
    assert!(
        native
            .step_book(Ts(CUT.0 + 30_000), vec![], &ctx, &mut Quiet::default())?
            .is_none()
    );
    assert!(
        native
            .step_book(
                Ts(CUT.0 + 30_000),
                vec![],
                &ctx,
                &mut Quiet { fail_error: true }
            )
            .is_err()
    );
    assert_eq!(native.last_evaluated_context(), Some(&confirmed));
    let capture = Ts(second.0 + Dur::MINUTE.0);
    assert_eq!(confirmed.age_at(capture), Some(Dur::MINUTE));
    let saved = native.capture_aux_snapshot(capture)?;
    let pointer = write_checkpoint(root.path(), "checkpoint", &saved, codec())?;
    let loaded = read_checkpoint(root.path(), &pointer, codec())?;
    let mut restored = ScenarioDriver::create(&book, settings, CUT, &[])?;
    let limits = SnapshotLimits {
        max_entries: 10_000,
        max_string_bytes: 10_000,
    };
    restored.restore_aux_snapshot_checked(loaded, capture, limits)?;
    assert_eq!(restored.last_evaluated_context(), Some(&confirmed));
    assert!(std::ptr::eq(
        restored
            .evaluated_text_envelope()
            .ok_or("cold selected text")?,
        text_ctx.selected_envelope(2).ok_or("original row")?
    ));
    for damage in 0..4 {
        let mut bad = saved.clone();
        let value = bad.evaluated_context.as_mut().ok_or("saved evaluation")?;
        match damage {
            0 => value.text.as_mut().ok_or("selected text")?.row_index = 0,
            1 => value.text.as_mut().ok_or("selected text")?.input_hash = Digest32([9; 32]),
            2 => value.macro_regime.as_mut().ok_or("macro reading")?.vix += 1,
            _ => value.assessed_at = Ts(capture.0 + 1),
        }
        assert!(
            restored
                .restore_aux_snapshot_checked(bad, capture, limits)
                .is_err()
        );
        assert_eq!(restored.last_evaluated_context(), Some(&confirmed));
    }
    let mut without = saved.clone();
    without.evaluated_context = None;
    let original_entries = without.allocation_size()?.0;
    let total_entries = saved.allocation_size()?.0;
    let tight = SnapshotLimits {
        max_entries: original_entries.max(total_entries - original_entries),
        ..limits
    };
    assert!(tight.max_entries < total_entries);
    let refusal = restored
        .restore_aux_snapshot_checked(saved, capture, tight)
        .err()
        .ok_or("combined budget refusal")?;
    assert!(
        refusal
            .to_string()
            .contains("aggregate auxiliary allocation")
    );
    assert_eq!(restored.last_evaluated_context(), Some(&confirmed));
    Ok(())
}

#[test]
fn evaluated_context_codec_preserves_exact_mass_zero_grid_and_measured_silent_axis() -> Fallible<()>
{
    let assessed = Ts(LiqMapPolicy::INITIAL.epoch.0);
    let huge = (1i128 << 90) + 123;
    let value = EvaluatedContext {
        assessed_at: assessed,
        evidence_fed: true,
        liquidation: Some(LiqMapSnapshot {
            symbol: Symbol::BTC,
            at: assessed,
            available_at: assessed,
            epoch: Ts(0),
            bucket_width: Px(10),
            buckets: vec![LiqBucket {
                lo: Px(0),
                hi: Px(10),
                long_liq: Money(huge),
                short_liq: Money(huge + 1),
            }],
            intervals: 2016,
            intervals_with_oi: 1,
            intervals_with_venue: 0,
        }),
        macro_regime: None,
        macro_surprise: None,
        vol_regime: None,
        gamma: None,
        cross_venue: None,
        data_axes: DataAxisReadings {
            sentiment: Some(AxisReading {
                direction: AxisDirection::Silent,
                value_e8: 50 * E8,
                available_at: assessed,
                provenance: crypto_domain::envelope::Provenance::CModelled,
            }),
            ..DataAxisReadings::default()
        },
        text: None,
    };
    value.validate_time(assessed)?;
    let root = tempfile::tempdir()?;
    let dto = EvaluatedContextSnapshot::from(&value);
    let pointer = write_checkpoint(root.path(), "checkpoint", &dto, codec())?;
    let loaded: EvaluatedContextSnapshot = read_checkpoint(root.path(), &pointer, codec())?;
    assert_eq!(EvaluatedContext::from(loaded), value);
    for damage in 0..4 {
        let mut bad = value.clone();
        let snapshot = bad.liquidation.as_mut().ok_or("liquidation")?;
        match damage {
            0 => snapshot.buckets[0].lo = Px(-10),
            1 => snapshot.buckets[0].hi = Px(11),
            2 => snapshot.buckets[0].long_liq = Money(-1),
            _ => snapshot.buckets[0].short_liq = Money(i128::MAX),
        }
        assert!(bad.validate_time(assessed).is_err());
    }
    let malformed = serde_json::to_string(&dto)?.replace("SILENT", "UNREGISTERED");
    assert!(serde_json::from_str::<EvaluatedContextSnapshot>(&malformed).is_err());
    Ok(())
}
