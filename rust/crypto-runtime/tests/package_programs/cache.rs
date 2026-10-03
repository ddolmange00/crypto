//! Production driver's bounded TF observation path. Empty/gapped history stays explicitly missing.
use super::super::{Fallible, book_fixture, kernel_fixture};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::kernel::symbol::LineSink;
use crypto_runtime::replay::context::EMPTY_CONTEXT;
use crypto_runtime::replay::driver::{BookContext, ReplaySettings, ScenarioDriver};
use crypto_scenario::book::NoPackages;

#[test]
fn actual_driver_retains_confirmed_h4_until_next_close_then_replaces_gap() -> Fallible<()> {
    let config = kernel_fixture::synthetic_config()?;
    let tfs = [Tf::H1, Tf::H4];
    let book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    let settings = ReplaySettings {
        venue: config.venue,
        symbol: Symbol::BTC,
        tick: config.tick,
        map: &config.policies.map,
        lsm: &config.policies.lsm,
        trend: &config.policies.trend,
        scenario: &config.policies.scenario,
        stfs: &tfs,
        history_start: book_fixture::hour(-24),
        trend_bars: config.trend_bars,
        config_hash: config.config_hash,
        context: &EMPTY_CONTEXT,
        switches: config.policies.context,
        macro_ctx: &config.macro_ctx,
        text_ctx: &config.text_ctx,
        options_ctx: &config.options_ctx,
        cross_venue_ctx: &config.cross_venue_ctx,
    };
    let mut driver = ScenarioDriver::create(&book, settings, book_fixture::hour(8), &[])?;
    assert!(driver.lanes().iter().all(|lane| lane.trend.is_none()));
    assert!(driver.management_providers(Tf::H1).is_none());
    assert!(driver.management_providers(Tf::H4).is_none());
    let ctx = BookContext {
        campaigns: &[],
        fills: &[],
        btc: &[],
        packages: &NoPackages,
        late: false,
    };
    let mut sink = LineSink::default();
    for hour in [4, 5, 8] {
        let at = book_fixture::hour(hour);
        let closed = driver.close_lanes(at, &mut sink)?;
        driver.step_book(at, closed, &ctx, &mut sink)?;
        let (h1_at, h1_records) = driver.management_providers(Tf::H1).ok_or("H1 providers")?;
        let (h4_at, h4_records) = driver.management_providers(Tf::H4).ok_or("H4 providers")?;
        assert_eq!(h1_at, at);
        assert_eq!(h4_at, book_fixture::hour(if hour < 8 { 4 } else { 8 }));
        assert!(h1_records.len() <= 6 && h4_records.len() <= 6);
        let h4 = driver
            .lanes()
            .into_iter()
            .find(|lane| lane.stf == Tf::H4)
            .ok_or("H4 lane")?
            .trend
            .ok_or("H4 close observation")?;
        assert_eq!(
            h4.available_at,
            book_fixture::hour(if hour < 8 { 4 } else { 8 })
        );
        assert_eq!(
            h4.valid_until,
            book_fixture::hour(if hour < 8 { 8 } else { 12 })
        );
        assert!(h4.value.is_none());
    }
    assert!(driver.book().read_open_card_ids().is_empty());
    Ok(())
}
