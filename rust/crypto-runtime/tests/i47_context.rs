//! I47 filesystem/PIT contracts. Synthetic worktree temp roots only; no operating lake.
mod i47_fixture;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::symbol::{CORE_SYMBOLS, Symbol};
use crypto_runtime::replay::context::{CrossVenueContext, MacroContext};
use crypto_runtime::replay::context::{
    cot_ctx::CotContext, liquidity_ctx::LiquidityContext, oi_aggregate_ctx::OiAggregateContext,
    sentiment_ctx::SentimentContext,
};
use crypto_scenario::data_axes::AxisDirection;
use i47_fixture::*;

#[test]
fn loaders_refuse_missing_wrong_schema_and_unordered_source_rows() -> Fallible<()> {
    for axis in 0..4 {
        let dir = temp_root()?;
        seed(dir.path())?;
        let (path, schema, symbol, rows) = match axis {
            0 => (
                "sentiment/fear_greed.v1.json",
                "crypto.v3.fear_greed.v1",
                None,
                vec![
                    sentiment(10, BASE, BASE + 1),
                    sentiment(80, BASE + Dur::DAY.0, BASE + Dur::DAY.0 + 1),
                ],
            ),
            1 => (
                "liquidity/stablecoin_supply.v1.json",
                "crypto.v3.stablecoin_supply.v1",
                None,
                vec![
                    serde_json::json!({"at_us":BASE,"available_at_us":BASE+1,"total_circulating_usd_e8":100}),
                    serde_json::json!({"at_us":BASE+Dur::DAY.0,"available_at_us":BASE+Dur::DAY.0+1,"total_circulating_usd_e8":101}),
                ],
            ),
            2 => (
                "positioning/cftc_tff_btc.v1.json",
                "crypto.v3.cftc_tff.v1",
                Some("BTC"),
                cot_rows(Symbol::BTC, 2, true)?,
            ),
            _ => (
                "cross_venue/oi_aggregate_btc.v1.json",
                "crypto.v3.cross_venue_oi_aggregate.v1",
                Some("BTC"),
                oi_rows(6250),
            ),
        };
        let load = || match axis {
            0 => SentimentContext::load(dir.path(), END).map(|_| ()),
            1 => LiquidityContext::load(dir.path(), END).map(|_| ()),
            2 => CotContext::load(dir.path(), END).map(|_| ()),
            _ => OiAggregateContext::load(dir.path(), END).map(|_| ()),
        };
        std::fs::remove_file(dir.path().join(path))?;
        assert!(load().is_err(), "missing {axis}");
        write(dir.path(), path, "{broken json")?;
        assert!(load().is_err(), "malformed {axis}");
        write(dir.path(), path, &document("wrong", symbol, rows.clone()))?;
        assert!(load().is_err(), "schema {axis}");
        let mut unordered = rows;
        unordered.reverse();
        write(dir.path(), path, &document(schema, symbol, unordered))?;
        assert!(load().is_err(), "order {axis}");
    }
    Ok(())
}

#[test]
fn all_axes_wait_for_publication_and_preserve_unknowns() -> Fallible<()> {
    let dir = temp_root()?;
    seed(dir.path())?;
    write(
        dir.path(),
        "sentiment/fear_greed.v1.json",
        &document(
            "crypto.v3.fear_greed.v1",
            None,
            vec![sentiment(20, BASE, BASE + Dur::HOUR.0)],
        ),
    )?;
    let sentiment = SentimentContext::load(dir.path(), END)?;
    assert_eq!(sentiment.read(Ts(BASE)), None);
    assert_eq!(
        sentiment.read(Ts(BASE + Dur::HOUR.0)).map(|r| r.direction),
        Some(AxisDirection::SupportsLong)
    );
    assert_eq!(sentiment.read(Ts(BASE + 2 * Dur::DAY.0 + 1)), None);
    write(
        dir.path(),
        "liquidity/stablecoin_supply.v1.json",
        &supply_document(2, Dur::DAY.0 + 6 * Dur::HOUR.0),
    )?;
    let liquidity = LiquidityContext::load(dir.path(), END)?;
    let day30 = BASE + 30 * Dur::DAY.0;
    assert_eq!(liquidity.read(Ts(day30 + Dur::DAY.0)), None);
    assert_eq!(
        liquidity
            .read(Ts(day30 + Dur::DAY.0 + 6 * Dur::HOUR.0))
            .map(|r| r.direction),
        Some(AxisDirection::SupportsLong)
    );
    assert_eq!(
        liquidity.rows[0].total_circulating_usd_e8.0,
        25_000_000_000_000_000_000
    );
    let cotrows = cot_rows(Symbol::BTC, 52, true)?;
    let at = cot_at(&cotrows)?;
    write_cot(dir.path(), Symbol::BTC, cotrows.clone())?;
    let cot = CotContext::load(dir.path(), END)?;
    assert_eq!(
        cot.read(Symbol::BTC, Ts(at.0 - 3 * Dur::DAY.0))
            .map(|r| r.direction),
        Some(AxisDirection::Silent),
        "Tuesday still reads the previously published week, not the new crowded position"
    );
    assert_eq!(cot.read(Symbol::BTC, Ts(at.0 - 1)), None);
    assert_eq!(
        cot.read(Symbol::BTC, at).map(|r| r.direction),
        Some(AxisDirection::SupportsShort)
    );
    for symbol in [Symbol::SOL, Symbol::XRP, Symbol::BNB] {
        assert_eq!(cot.read(symbol, at), None);
    }
    let mut incomplete = cotrows;
    incomplete.pop();
    write_cot(dir.path(), Symbol::BTC, incomplete)?;
    assert_eq!(
        CotContext::load(dir.path(), END)?.read(Symbol::BTC, at),
        None
    );
    let mut hourly = oi_rows(6250);
    let oi_at = Ts(BASE + 23 * Dur::HOUR.0 + 1);
    write_oi(dir.path(), Symbol::BTC, hourly.clone())?;
    let oi = OiAggregateContext::load(dir.path(), END)?;
    assert_eq!(oi.read(Symbol::BTC, Ts(oi_at.0 - 1)), None);
    assert_eq!(
        oi.read(Symbol::BTC, oi_at).map(|r| r.direction),
        Some(AxisDirection::SupportsShort)
    );
    hourly[10]["complete"] = serde_json::json!(false);
    write_oi(dir.path(), Symbol::BTC, hourly.clone())?;
    assert_eq!(
        OiAggregateContext::load(dir.path(), END)?.read(Symbol::BTC, oi_at),
        None
    );
    hourly[10]["complete"] = serde_json::json!(true);
    hourly[10]["available_at_us"] = serde_json::json!(oi_at.0 + Dur::DAY.0);
    write_oi(dir.path(), Symbol::BTC, hourly)?;
    assert_eq!(
        OiAggregateContext::load(dir.path(), END)?.read(Symbol::BTC, oi_at),
        None,
        "one receipt-delayed contributing hour cannot be washed to zero"
    );
    Ok(())
}

#[test]
fn existing_transports_load_only_opted_in_axes() -> Fallible<()> {
    let dir = temp_root()?;
    // OFF neither reads nor requires any new artifacts.
    let macro_off = MacroContext::load(dir.path(), switches(), (BASE, END))?;
    let cross_off = CrossVenueContext::load(dir.path(), switches(), END)?;
    assert!(macro_off.data_axes.identity().is_none());
    assert!(cross_off.identity().oi_aggregate.is_none());
    assert_eq!(
        macro_off.data_axes.read(Symbol::BTC, Ts(BASE)),
        Default::default()
    );
    seed(dir.path())?;
    write(
        dir.path(),
        "sentiment/fear_greed.v1.json",
        &document(
            "crypto.v3.fear_greed.v1",
            None,
            vec![sentiment(10, BASE, BASE)],
        ),
    )?;
    let macro_on = MacroContext::load(dir.path(), all_axes(), (BASE, END))?;
    let cross_on = CrossVenueContext::load(dir.path(), all_axes(), END)?;
    assert!(
        macro_on
            .data_axes
            .read(Symbol::BTC, Ts(BASE))
            .sentiment
            .is_some()
    );
    assert!(macro_on.read_windows(Ts(BASE)).is_empty());
    assert!(macro_on.read_regime(Ts(BASE)).is_none());
    assert!(cross_on.read(Symbol::BTC, Ts(BASE)).is_none());
    assert!(cross_on.identity().oi_aggregate.is_some());
    // COT/OI empty files are covered by Unknown; no structural requirement for alts' COT files.
    for symbol in CORE_SYMBOLS {
        assert_eq!(
            cross_on
                .oi_aggregate
                .as_ref()
                .and_then(|c| c.read(symbol, Ts(BASE))),
            None
        );
    }
    Ok(())
}

#[test]
fn cot_sums_base_units_instead_of_averaging_market_ratios() -> Fallible<()> {
    let dir = temp_root()?;
    seed(dir.path())?;
    let mut rows = cot_rows(Symbol::BTC, 52, true)?;
    let at = cot_at(&rows)?;
    // Large standard contract market is crowded LONG; much smaller micro market is SHORT.
    // The base-weighted aggregate remains long; equal market-ratio averaging would be zero.
    let last = rows.len() - 1;
    rows[last]["lev_money_long_base_e8"] = serde_json::json!(0);
    rows[last]["lev_money_short_base_e8"] = serde_json::json!(10000);
    write_cot(dir.path(), Symbol::BTC, rows)?;
    assert_eq!(
        CotContext::load(dir.path(), END)?
            .read(Symbol::BTC, at)
            .map(|r| r.direction),
        Some(AxisDirection::SupportsShort)
    );
    Ok(())
}

#[test]
fn a_symbol_run_requires_only_its_inputs_and_off_ignores_loaded_readings() -> Fallible<()> {
    use crypto_runtime::replay::context::data_axes::read_data_axes;
    let dir = temp_root()?;
    let cot_only = crypto_runtime::replay::context::ContextSwitches {
        cot: true,
        ..switches()
    };
    let alt = MacroContext::load_for_symbols(dir.path(), cot_only, (BASE, END), &[Symbol::SOL])?;
    assert!(alt.data_axes.read(Symbol::SOL, Ts(BASE)).cot.is_none());
    write_cot(dir.path(), Symbol::BTC, cot_rows(Symbol::BTC, 52, true)?)?;
    assert!(
        MacroContext::load_for_symbols(dir.path(), cot_only, (BASE, END), &[Symbol::BTC]).is_ok()
    );
    let oi_only = crypto_runtime::replay::context::ContextSwitches {
        oi_aggregate: true,
        ..switches()
    };
    write_oi(dir.path(), Symbol::BTC, oi_rows(6250))?;
    let cross = CrossVenueContext::load_for_symbols(dir.path(), oi_only, END, &[Symbol::BTC])?;
    let at = Ts(BASE + 23 * Dur::HOUR.0 + 1);
    let on = read_data_axes(
        &Default::default(),
        cross.oi_aggregate.as_ref(),
        oi_only,
        Symbol::BTC,
        at,
    );
    assert!(on.oi_aggregate.is_some());
    assert_eq!(
        read_data_axes(
            &Default::default(),
            cross.oi_aggregate.as_ref(),
            switches(),
            Symbol::BTC,
            at
        ),
        Default::default()
    );
    Ok(())
}
