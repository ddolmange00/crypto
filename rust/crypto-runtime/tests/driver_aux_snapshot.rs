//! A fresh auxiliary owner imports an in-flight cost window, then consumes real minutes.
//! Book/history and authority are independent checkpoint components.
mod kernel_fixture;
use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_runtime::dump::DumpError;
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_runtime::replay::driver::{ReplaySettings, ReplaySink, ScenarioDriver};
use crypto_runtime::replay::lines::{ErrorLine, FunnelLine, RevisionLine};
use kernel_fixture::{Fallible, MINUTE, SYNTH_START};

#[derive(Default)]
struct Collect(Vec<String>);
impl ReplaySink for Collect {
    fn write_package_decision(
        &mut self,
        row: &crypto_scenario::book::PackageDecisionRecord,
    ) -> Result<(), DumpError> {
        self.0.push(serde_json::to_string(row)?);
        Ok(())
    }
    fn write_package_review(
        &mut self,
        row: &crypto_scenario::book::PackageReviewRecord,
    ) -> Result<(), DumpError> {
        self.0.push(serde_json::to_string(row)?);
        Ok(())
    }
    fn write_revision(&mut self, row: &RevisionLine) -> Result<(), DumpError> {
        self.0.push(serde_json::to_string(row)?);
        Ok(())
    }
    fn write_funnel(&mut self, row: &FunnelLine) -> Result<(), DumpError> {
        self.0.push(serde_json::to_string(row)?);
        Ok(())
    }
    fn write_error(&mut self, row: &ErrorLine) -> Result<(), DumpError> {
        self.0.push(serde_json::to_string(row)?);
        Ok(())
    }
    fn record_step(&mut self, _: u64, _: Option<u64>) {}
}

fn cost_bits(driver: &ScenarioDriver<'_>) -> (Option<u64>, Option<u64>) {
    let costs = driver.costs();
    (
        costs.atr_1m.map(f64::to_bits),
        costs.atr_5m.map(f64::to_bits),
    )
}

#[test]
fn fresh_cost_owner_restores_partial_five_minute_then_gap_and_retention() -> Fallible<()> {
    let config = kernel_fixture::synthetic_config()?;
    let bars: Vec<Bar> = (0..180)
        .filter(|i| *i != 91)
        .map(|i| {
            let open = 10_000.0 + (i % 17) as f64;
            let range = (i % 5) as f64 + 2.0;
            kernel_fixture::minute_bar(
                SYNTH_START + i * MINUTE,
                open,
                open + range,
                open - range,
                open + 1.0,
            )
        })
        .collect::<Fallible<_>>()?;
    let book = kernel_fixture::synthetic_book(&bars)?;
    let settings = ReplaySettings {
        venue: config.venue,
        symbol: crypto_domain::symbol::Symbol::BTC,
        tick: config.tick,
        map: &config.policies.map,
        lsm: &config.policies.lsm,
        trend: &config.policies.trend,
        scenario: &config.policies.scenario,
        stfs: &config.stfs,
        history_start: Ts(SYNTH_START),
        trend_bars: config.trend_bars,
        config_hash: config.config_hash,
        context: &EMPTY_CONTEXT,
        switches: config.policies.context,
        macro_ctx: &config.macro_ctx,
        text_ctx: &config.text_ctx,
        options_ctx: &config.options_ctx,
        cross_venue_ctx: &config.cross_venue_ctx,
    };
    let last = bars.last().ok_or("last bar")?.close_time()?;
    let mut native = ScenarioDriver::create(&book, settings, last, &[])?;
    let mut restored = ScenarioDriver::create(&book, settings, last, &[])?;
    let mut sink = Collect::default();
    for bar in &bars[..77] {
        native.feed_minute(bar, &mut sink)?;
    }
    let at = bars[76].close_time()?;
    let saved = native.capture_aux_snapshot(at)?;
    let limits = SnapshotLimits {
        max_entries: 10_000,
        max_string_bytes: 10_000,
    };
    assert_eq!(cost_bits(&restored), (None, None));
    assert!(cost_bits(&native).0.is_some() && cost_bits(&native).1.is_some());
    let wire = serde_json::to_vec(&saved)?;
    restored.restore_aux_snapshot_checked(serde_json::from_slice(&wire)?, at, limits)?;
    assert_eq!(cost_bits(&native), cost_bits(&restored));
    // Each child fits this entry budget, but their combined retained state does not.
    let agg = &saved.five.aggregator;
    let child_entries = saved.five.bars.len()
        + agg.minutes.len()
        + agg.pending.len()
        + agg.materialized.len()
        + agg.sealed.len()
        + agg.derived_tfs.len();
    let tight = SnapshotLimits {
        max_entries: child_entries.max(saved.recent.len()),
        ..limits
    };
    let refusal = restored
        .restore_aux_snapshot_checked(saved.clone(), at, tight)
        .err()
        .ok_or("aggregate entry limit should refuse")?;
    assert!(
        refusal
            .to_string()
            .contains("aggregate auxiliary allocation")
    );
    let tight_text = SnapshotLimits {
        max_string_bytes: 100,
        ..limits
    };
    assert!(
        restored
            .restore_aux_snapshot_checked(saved.clone(), at, tight_text)
            .is_err()
    );
    let mut bad = saved;
    bad.btc_input_digest = crypto_domain::ids::Digest32([99; 32]);
    assert!(
        restored
            .restore_aux_snapshot_checked(bad, at, limits)
            .is_err()
    );
    assert_eq!(
        wire,
        serde_json::to_vec(&restored.capture_aux_snapshot(at)?)?
    );
    for bar in &bars[77..] {
        let mut left = Collect::default();
        let mut right = Collect::default();
        native.feed_minute(bar, &mut left)?;
        restored.feed_minute(bar, &mut right)?;
        assert_eq!(left.0, right.0);
        assert_eq!(
            cost_bits(&native),
            cost_bits(&restored),
            "cost at {:?}",
            bar.open_time
        );
        assert_eq!(native.recent_minutes(), restored.recent_minutes());
    }
    assert_eq!(
        serde_json::to_vec(&native.capture_aux_snapshot(last)?)?,
        serde_json::to_vec(&restored.capture_aux_snapshot(last)?)?
    );
    Ok(())
}
