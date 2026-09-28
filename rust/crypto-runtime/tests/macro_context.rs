//! Context layer ③ (PLAN I38-c C90-18 · C90-19; `crypto_runtime::replay::context::macro_ctx`) on the lake's real
//! macro artifacts: the calendar's instants agree with the US daylight rule and give the D-30 windows of the known
//! August 2026 releases (T85 bounds), the regime reads first releases PIT only — a context cut at `t` reads the same as
//! the full one for every step up to `t` (T48, no later vintage, no future row) — and on the BTC August 2026 kernel
//! replay the windows block risk increase only (no stage order posted inside a window, arm ㉔), while the regime
//! (arm ㉕) changes card evidence only. `--nocapture` prints the card / entry differences of each arm.
mod kernel_fixture;

use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::num::Ts;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_runtime::replay::context::{ContextSwitches, MacroContext};
use crypto_runtime::replay::kernel_run::{KernelRunSpec, execute_kernel_run_observed};
use crypto_scenario::macro_ctx::MacroEventKind;
use kernel_fixture::*;

/// 2026-09-01T00:00:00Z.
const SEP_2026: i64 = 1_788_220_800_000_000;

fn utc(day_us: i64, hour: i64, minute: i64) -> Ts {
    Ts(day_us + hour * HOUR + minute * MINUTE)
}

fn day(offset_days: i64) -> i64 {
    AUG_2026 + offset_days * 24 * HOUR
}

fn load(to_us: i64) -> Fallible<MacroContext> {
    let root = repo_root().join("data/lake");
    Ok(MacroContext::load(
        &root,
        ContextSwitches::V3_INITIAL,
        (AUG_2026, to_us),
    )?)
}

#[test]
fn calendar_instants_follow_the_us_rule_and_give_the_d30_windows() -> Fallible<()> {
    let ctx = load(SEP_2026)?;
    let calendar = ctx.calendar.as_ref().ok_or("calendar loaded")?;
    let august: Vec<(MacroEventKind, Ts)> = calendar
        .events
        .iter()
        .filter(|e| e.release_at.0 >= AUG_2026 && e.release_at.0 < SEP_2026)
        .map(|e| (e.kind, e.release_at))
        .collect();
    // EDT (UTC−4): 08:30 ET = 12:30Z. CPI 08-12, NFP 08-07, PCE 08-26; FOMC 2026-07-29 is July.
    assert_eq!(
        august,
        vec![
            (MacroEventKind::Nfp, utc(day(6), 12, 30)),
            (MacroEventKind::Cpi, utc(day(11), 12, 30)),
            (MacroEventKind::Pce, utc(day(25), 12, 30)),
        ]
    );
    let active = |at: Ts| ctx.is_event_window(at);
    assert!(!active(utc(day(11), 12, 24)));
    assert!(active(utc(day(11), 12, 25)));
    assert!(active(utc(day(11), 12, 44)));
    assert!(!active(utc(day(11), 12, 45)));
    // 2026-07-29 14:00 EDT: held by a window that can meet its D-30 span, not by the August window (the loader
    // keeps only events released from the window start minus the longest after-span).
    let fomc = utc(day(-3), 18, 0);
    let holds = |ctx: &MacroContext| {
        ctx.calendar.as_ref().is_some_and(|c| {
            c.events
                .iter()
                .any(|e| e.kind == MacroEventKind::Fomc && e.release_at == fomc)
        })
    };
    assert!(!holds(&load(SEP_2026 - 24 * HOUR)?));
    assert!(holds(&load_window(fomc.0 - HOUR, SEP_2026)?));
    Ok(())
}

#[test]
fn t48_the_regime_reads_first_releases_available_by_the_step_only() -> Fallible<()> {
    let full = load(SEP_2026)?;
    let mut labels = BTreeMap::new();
    for hour in (0..31 * 24).step_by(6) {
        let at = Ts(AUG_2026 + hour * HOUR);
        let cut = MacroContext::load(
            &repo_root().join("data/lake"),
            ContextSwitches::V3_INITIAL,
            (AUG_2026, at.0.max(AUG_2026 + HOUR)),
        )?;
        let regime = full.read_regime(at);
        assert_eq!(
            regime,
            cut.read_regime(at),
            "future rows changed the reading at {at:?}"
        );
        let regime = regime.ok_or("regime known in August 2026")?;
        assert!(regime.available_at <= at);
        *labels.entry(format!("{:?}", regime.risk)).or_insert(0usize) += 1;
    }
    let daily = full.daily.as_ref().ok_or("daily loaded")?;
    for series in [
        &daily.set.sp500,
        &daily.set.vix,
        &daily.set.ust10y,
        &daily.set.dollar,
    ] {
        assert!(
            series
                .iter()
                .all(|o| o.available_at.0 <= SEP_2026 && o.available_at > o.day)
        );
    }
    eprintln!("august 2026 regime labels every 6h: {labels:?}");
    Ok(())
}

/// What a kernel run did, per transition kind and per card.
#[derive(Default)]
struct RunTally {
    kinds: BTreeMap<String, usize>,
    window_tags: BTreeSet<String>,
    macro_items: BTreeMap<String, String>,
    surprise_items: BTreeMap<String, String>,
    orders: Vec<(i64, String)>,
    triggers: Vec<(i64, String)>,
    /// Every chained transition as `(barrier, kind, payload)` (the decisions without the chain identity).
    stream: Vec<String>,
}

fn run(spec: &KernelRunSpec) -> Fallible<RunTally> {
    let mut tally = RunTally::default();
    let mut observe = |at: Ts, chained: &[crypto_runtime::chain::DurableTransition]| {
        for t in chained {
            *tally.kinds.entry(format!("{:?}", t.kind)).or_default() += 1;
            tally
                .stream
                .push(format!("{} {:?} {}", at.0, t.kind, t.payload));
            let p = &t.payload;
            match t.kind {
                K::ScenarioCreated | K::ScenarioRevised => {
                    let card = p["card_id"].as_str().unwrap_or("?").to_string();
                    let tags = p["tags"].as_array().into_iter().flatten();
                    if tags.clone().any(|tag| tag.as_str() == Some("EVENT_WINDOW")) {
                        tally.window_tags.insert(card.clone());
                    }
                    for list in ["supporting_evidence", "conflicting_evidence"] {
                        for item in p[list].as_array().into_iter().flatten() {
                            if item["source"].as_str() == Some("MACRO_REGIME") {
                                tally.macro_items.insert(card.clone(), list.to_string());
                            }
                            if item["source"].as_str() == Some("MACRO_SURPRISE") {
                                tally.surprise_items.insert(card.clone(), list.to_string());
                            }
                        }
                    }
                }
                K::OrderIntent if !p["reduce_only"].as_bool().unwrap_or(true) => {
                    tally
                        .orders
                        .push((at.0, format!("{} {}", p["card_id"], p["stage"])));
                }
                K::TriggerObserved => {
                    tally.triggers.push((
                        at.0,
                        format!("{} {} {}", p["card_id"], p["stage"], p["decision"]),
                    ));
                }
                _ => {}
            }
        }
    };
    execute_kernel_run_observed(spec, None, None, &mut observe)?;
    Ok(tally)
}

fn august_spec(switches: ContextSwitches) -> KernelRunSpec {
    let mut spec = lake_spec("macro_arm", AUG_2026, 31, true);
    spec.to_us = SEP_2026;
    spec.policies.context = switches;
    spec
}

/// T85 on the real month: no stage order is posted and no trigger qualifies inside a D-30 window with the windows
/// on, and no card carries `EVENT_WINDOW` with them off (㉔). Whether the month's decisions differ is printed, not
/// asserted (the DecisionHash always differs: the switch is in the fingerprint, i.e. the chain genesis).
#[test]
fn event_windows_block_risk_increase_only() -> Fallible<()> {
    let on = run(&august_spec(ContextSwitches::V3_INITIAL))?;
    let off = run(&august_spec(ContextSwitches {
        event_window: false,
        ..ContextSwitches::V3_INITIAL
    }))?;
    let ctx = load(SEP_2026)?;
    let inside = |at: &i64| ctx.is_event_window(Ts(*at));
    assert!(
        on.orders.iter().all(|(at, _)| !inside(at)),
        "{:?}",
        on.orders
    );
    assert!(
        on.triggers.iter().all(|(at, _)| !inside(at)),
        "{:?}",
        on.triggers
    );
    assert!(off.window_tags.is_empty());
    let off_inside: Vec<_> = off.orders.iter().filter(|(at, _)| inside(at)).collect();
    let same = on.stream == off.stream;
    eprintln!(
        "㉔ on/off: same decisions {same} · EVENT_WINDOW cards {:?} · off-run stage orders inside windows {off_inside:?} · kinds on {:?} off {:?}",
        on.window_tags, on.kinds, off.kinds
    );
    Ok(())
}

/// ㉕: the regime puts `MACRO_REGIME` items on cards and nothing else changes kind counts.
#[test]
fn macro_regime_changes_card_evidence_only() -> Fallible<()> {
    let on = run(&august_spec(ContextSwitches::V3_INITIAL))?;
    let off = run(&august_spec(ContextSwitches {
        macro_regime: false,
        ..ContextSwitches::V3_INITIAL
    }))?;
    assert!(!on.macro_items.is_empty(), "no MACRO_REGIME item on a card");
    assert!(off.macro_items.is_empty());
    assert_eq!(on.kinds, off.kinds, "same transitions of every kind");
    assert_eq!(on.orders, off.orders);
    eprintln!("㉕ MACRO_REGIME items by card: {:?}", on.macro_items);
    assert_ne!(
        on.stream, off.stream,
        "the items are in the revision payloads"
    );
    Ok(())
}

/// ㉖: the CPI · NFP · PCE surprise puts `MACRO_SURPRISE` items on cards created/revised within the post-release
/// window and nothing else changes kind counts (PLAN I38-f).
#[test]
fn macro_surprise_changes_card_evidence_only() -> Fallible<()> {
    let on = run(&august_spec(ContextSwitches::V3_INITIAL))?;
    let off = run(&august_spec(ContextSwitches {
        macro_surprise: false,
        ..ContextSwitches::V3_INITIAL
    }))?;
    assert!(
        !on.surprise_items.is_empty(),
        "no MACRO_SURPRISE item on a card"
    );
    assert!(off.surprise_items.is_empty());
    assert_eq!(on.kinds, off.kinds, "same transitions of every kind");
    assert_eq!(on.orders, off.orders);
    eprintln!("㉖ MACRO_SURPRISE items by card: {:?}", on.surprise_items);
    assert_ne!(
        on.stream, off.stream,
        "the items are in the revision payloads"
    );
    Ok(())
}

/// FX-0918-B (T101 contract vector, 2026-09-18, no release that day): with the macro layer on only card evidence
/// changes — the same transitions of every kind and the same stage orders as with both macro switches off.
#[test]
fn fx0918b_macro_layer_changes_card_evidence_only() -> Fallible<()> {
    let on = run(&fx0918b_spec())?;
    let mut spec = fx0918b_spec();
    spec.policies.context = ContextSwitches {
        event_window: false,
        macro_regime: false,
        ..ContextSwitches::V3_INITIAL
    };
    let off = run(&spec)?;
    assert!(on.window_tags.is_empty());
    assert_eq!(on.kinds, off.kinds);
    assert_eq!(on.orders, off.orders);
    eprintln!(
        "fx0918b MACRO_REGIME items {:?} · orders {:?} · kinds {:?}",
        on.macro_items, on.orders, on.kinds
    );
    Ok(())
}

/// 2018-01-01T00:00:00Z (the D-35 FINAL window start; only the macro artifacts are read here, never the locked
/// price lake).
const JAN_2018: i64 = 1_514_764_800_000_000;
/// 2020-01-01T00:00:00Z.
const JAN_2020: i64 = 1_577_836_800_000_000;

fn load_window(from_us: i64, to_us: i64) -> Fallible<MacroContext> {
    Ok(MacroContext::load(
        &repo_root().join("data/lake"),
        ContextSwitches::V3_INITIAL,
        (from_us, to_us),
    )?)
}

/// The artifacts reach back to the D-35 FINAL window: a 2018-2019 window loads with macro ON, the known releases
/// sit at their ET instants (EST and EDT), and the regime is readable on every day (200-observation warm-up and the
/// DTWEXB → DTWEXBGS splice included; UNKNOWN only right after the splice).
#[test]
fn artifacts_cover_the_2018_final_window() -> Fallible<()> {
    let ctx = load_window(JAN_2018, JAN_2020)?;
    let calendar = ctx.calendar.as_ref().ok_or("calendar")?;
    let has = |kind: MacroEventKind, at: Ts| {
        calendar
            .events
            .iter()
            .any(|e| e.kind == kind && e.release_at == at)
    };
    let jan12 = JAN_2018 + 11 * 24 * HOUR;
    assert!(
        has(MacroEventKind::Cpi, utc(jan12, 13, 30)),
        "CPI 2018-01-12 08:30 EST"
    );
    let mar21 = JAN_2018 + 79 * 24 * HOUR;
    assert!(
        has(MacroEventKind::Fomc, utc(mar21, 18, 0)),
        "FOMC 2018-03-21 14:00 EDT"
    );
    assert!(ctx.is_event_window(utc(mar21, 17, 45)));
    assert!(!ctx.is_event_window(utc(mar21, 18, 30)));
    let (mut known, mut unknown) = (0, Vec::new());
    for day in 0..730 {
        let at = Ts(JAN_2018 + day * 24 * HOUR + 20 * HOUR);
        match ctx.read_regime(at) {
            Some(regime) => {
                assert!(regime.available_at <= at);
                known += 1;
            }
            None => unknown.push(day),
        }
    }
    eprintln!("2018-2019 regime known {known}/730 days, unknown day offsets {unknown:?}");
    assert!(known >= 700, "{unknown:?}");
    Ok(())
}

/// Rows older than the lookback are not held: a window loaded with an earlier start reads the same windows and
/// regimes on the later window's steps (the lookback is long enough for every reading).
#[test]
fn the_lookback_bound_changes_no_reading() -> Fallible<()> {
    for (from, to) in [
        (AUG_2026, SEP_2026),
        (JAN_2018 + 400 * 24 * HOUR, JAN_2020 + 30 * 24 * HOUR),
    ] {
        let tight = load_window(from, to)?;
        let wide = load_window(JAN_2018, to)?;
        for hour in (0..(to - from) / HOUR).step_by(5) {
            let at = Ts(from + hour * HOUR);
            assert_eq!(tight.read_regime(at), wide.read_regime(at), "{at:?}");
            assert_eq!(tight.read_windows(at), wide.read_windows(at), "{at:?}");
        }
    }
    Ok(())
}

/// A pre-2021 kernel replay runs with macro ON: Kraken BTC 2020-07-20 ~ 2020-08-10 (after FINAL_LOCK HF1-KRAKEN),
/// holding FOMC 07-29, PCE 07-31 and NFP 08-07.
#[test]
fn a_pre_2021_kraken_window_replays_with_macro_on() -> Fallible<()> {
    let from = JAN_2020 + 201 * 24 * HOUR;
    let mut spec = lake_spec("kraken_2020", from, 21, true);
    spec.venue = crypto_domain::symbol::Venue::Kraken;
    let tally = run(&spec)?;
    let ctx = load_window(from, spec.to_us)?;
    let inside = |at: &i64| ctx.is_event_window(Ts(*at));
    assert!(tally.orders.iter().all(|(at, _)| !inside(at)));
    eprintln!(
        "kraken 2020-07-20..08-10: kinds {:?} · EVENT_WINDOW cards {} · MACRO_REGIME cards {}",
        tally.kinds,
        tally.window_tags.len(),
        tally.macro_items.len()
    );
    // The run is admitted (no calendar-coverage refusal) and reads the macro context; the map stays empty here
    // because the higher-TF warm-up cannot read into FINAL_LOCK HF1-KRAKEN (2018-2019), so no card can form.
    assert_eq!(tally.kinds.get("AuthorityChanged").copied(), Some(1));
    assert!(ctx.read_regime(Ts(from + 7 * 24 * HOUR)).is_some());
    Ok(())
}
