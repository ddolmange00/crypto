//! Protection evaluator: resident E_rt stop, mark source chain, retro `_LATE` fills,
//! idempotency, hysteresis and the protection-first boundary (PLAN I31 C80-03; STRATEGY §6
//! MGMT-05 · §9 EXEC-00 4 · 5 · 6-5; §3 OBS-07 MARK; T47 T82 T129 T130). Long campaign 1,
//! inventory 8, E_rt 98.00 (version 1), slip 0.05, tick 0.01 unless noted.
#[allow(dead_code)] // shared fixtures; each test file uses a part
mod fixtures;

use std::collections::BTreeMap;

use crypto_campaign::approval::SpentIntents;
use crypto_domain::authority::KillMode;
use crypto_domain::num::{Qty, Ts};
use crypto_domain::shadow::{MarkSource, ProtectionState, ProtectionStateFields, StopLine};
use crypto_domain::symbol::{Side, Symbol};
use crypto_shadow::costs::ShadowFeeSchedule;
use crypto_shadow::effect_gate::{
    CampaignExposure, EffectContext, EffectOutcome, EffectRequest, EffectVerdict, NoOpReason,
    effect_gate,
};
use crypto_shadow::protection::{
    BacklogEviction, JudgeBasis, MarkBar, MarkMinute, MarkSourceTracker, OfficialMark,
    ProtectionBook, ProtectionEval, ProtectionInput, ProtectionPolicy, ProtectionSourceChanged,
    StopLineAt, compute_protection_fill_key, protection_eval,
};
use fixtures::*;

const FEES: ShadowFeeSchedule = ShadowFeeSchedule::INITIAL;
const POLICY: ProtectionPolicy = ProtectionPolicy::INITIAL;

fn mark(ohlc: [i64; 4]) -> MarkBar {
    MarkBar {
        open: px(ohlc[0]),
        high: px(ohlc[1]),
        low: px(ohlc[2]),
        close: px(ohlc[3]),
    }
}

const QUIET: [i64; 4] = [9_900, 9_920, 9_880, 9_900];

fn empty_minute(minute: i64) -> MarkMinute {
    MarkMinute {
        open_time: at(minute),
        ws: None,
        sampled: None,
        official: None,
        last: None,
    }
}

fn evaluate(
    book: &ProtectionBook,
    state: &ProtectionState,
    inventory: Qty,
    marks: &BTreeMap<Ts, MarkMinute>,
    decision_at: Ts,
) -> Fallible<ProtectionEval> {
    let input = ProtectionInput {
        state,
        line_history: &[],
        inventory,
        inventory_history: &BTreeMap::from([(at(0), inventory)]),
        qty_step: Qty(1),
        marks,
        decision_at,
        slip: px(5),
        tick: TICK,
        fees: &FEES,
    };
    Ok(protection_eval(book, &input, &POLICY)?)
}

#[test]
fn a_past_breach_stops_only_surviving_entries_that_existed_at_that_minute() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let marks = marks_of([MarkMinute {
        ws: Some(mark([9_900, 9_920, 9_700, 9_800])),
        ..empty_minute(0)
    }]);
    let history = BTreeMap::from([(at(1), qty(3)), (at(3), qty(8))]);
    let book = ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?;
    let input = ProtectionInput {
        state: &state,
        line_history: &[],
        inventory: qty(8),
        inventory_history: &history,
        qty_step: Qty(1),
        marks: &marks,
        decision_at: at(4),
        slip: px(5),
        tick: TICK,
        fees: &FEES,
    };
    let result = protection_eval(&book, &input, &POLICY)?;
    let fill = result.fill.ok_or("the old three units breach")?;
    assert_eq!(
        (fill.fill.qty, fill.fill.filled_at, fill.fill.late),
        (qty(3), at(1), true)
    );
    assert_eq!(fill.fill.px, px(9_795));
    let fractional = BTreeMap::from([(at(1), Qty(qty(3).0 + 1)), (at(3), qty(8))]);
    let aligned = ProtectionInput {
        inventory_history: &fractional,
        qty_step: qty(1),
        ..input
    };
    let result = protection_eval(&book, &aligned, &POLICY)?;
    assert_eq!(
        result.fill.ok_or("step aligned old exposure")?.fill.qty,
        qty(3)
    );
    let tiny = BTreeMap::from([(at(1), Qty(qty(1).0 / 2)), (at(3), qty(8))]);
    let tiny_input = ProtectionInput {
        inventory_history: &tiny,
        qty_step: qty(1),
        ..input
    };
    let result = protection_eval(&book, &tiny_input, &POLICY)?;
    assert!(result.fill.is_none());
    assert_eq!(
        result
            .unfilled_breach
            .ok_or("positive sub-step exposure")?
            .eligible_qty,
        Qty(qty(1).0 / 2)
    );
    assert!(
        result.book.filled_versions().is_empty(),
        "a signal is not a fill"
    );
    assert!(
        protection_eval(
            &book,
            &ProtectionInput {
                qty_step: Qty(0),
                ..input
            },
            &POLICY
        )
        .is_err()
    );
    // Already exited old units are not available to a historical stop.
    let new_only = BTreeMap::from([(at(3), qty(5))]);
    let input = ProtectionInput {
        inventory: qty(5),
        inventory_history: &new_only,
        qty_step: Qty(1),
        ..input
    };
    assert!(protection_eval(&book, &input, &POLICY)?.fill.is_none());
    // Unknown / future / non-monotonic quantity histories cannot become protection inputs.
    for history in [
        BTreeMap::new(),
        BTreeMap::from([(at(5), qty(5))]),
        BTreeMap::from([(at(0), qty(8)), (at(3), qty(5))]),
    ] {
        let input = ProtectionInput {
            inventory_history: &history,
            qty_step: Qty(1),
            ..input
        };
        assert!(protection_eval(&book, &input, &POLICY).is_err());
    }
    Ok(())
}

fn marks_of(minutes: impl IntoIterator<Item = MarkMinute>) -> BTreeMap<Ts, MarkMinute> {
    minutes
        .into_iter()
        .map(|minute| (minute.open_time, minute))
        .collect()
}

#[test]
fn t82_intrabar_crash_after_a_structural_ratchet_fills_at_the_ratcheted_e_rt() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?.ratchet_realtime_stop(px(9_950), 1)?;
    let marks = marks_of([MarkMinute {
        ws: Some(mark([10_020, 10_030, 9_700, 9_750])),
        ..empty_minute(0)
    }]);
    let eval = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &state,
        qty(8),
        &marks,
        at(1),
    )?;
    let stop = eval.fill.ok_or("the crash breaches E_rt")?;
    assert_eq!(
        (stop.fill.px, stop.fill.qty),
        (px(9_945), qty(8)),
        "min(99.50, 100.20) − 0.05"
    );
    assert_eq!(
        stop.fill.intent_hash,
        compute_protection_fill_key(CAMPAIGN, 2)?
    );
    assert_eq!(stop.fill.fee, usdt_micros(397_800), "taker 0.0005 × 795.60");
    assert_eq!(
        (stop.basis, stop.fill.late, stop.beyond_stop),
        (JudgeBasis::MarkWs, false, false)
    );
    assert_eq!(stop.fill.filled_at, at(1));
    Ok(())
}

#[test]
fn prot_union_reads_the_last_trade_bar_when_samples_miss_the_intrabar_low() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let book = ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?;
    let sampled_only = MarkMinute {
        sampled: Some(mark([9_900, 9_910, 9_810, 9_820])),
        ..empty_minute(0)
    };
    let alone = evaluate(&book, &state, qty(8), &marks_of([sampled_only]), at(1))?;
    assert_eq!(alone.fill, None);
    let with_last = MarkMinute {
        last: Some(mark([9_900, 9_910, 9_790, 9_800])),
        ..sampled_only
    };
    let union = evaluate(&book, &state, qty(8), &marks_of([with_last]), at(1))?;
    let stop = union.fill.ok_or("S4 shows the breach S2 missed")?;
    assert_eq!(
        (stop.basis, stop.fill.px),
        (JudgeBasis::ProtUnion, px(9_795))
    );
    Ok(())
}

#[test]
fn an_s3_bar_received_inside_sixty_seconds_fills_a_missed_breach_late_exactly_once() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let sampled = MarkMinute {
        sampled: Some(mark([9_900, 9_910, 9_810, 9_820])),
        ..empty_minute(0)
    };
    let first = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &state,
        qty(8),
        &marks_of([sampled]),
        at(1),
    )?;
    assert_eq!(first.fill, None, "provisional: S2 saw no breach");
    let official = |received_at: Ts| MarkMinute {
        official: Some(OfficialMark {
            bar: mark([9_900, 9_910, 9_780, 9_800]),
            received_at,
        }),
        ..sampled
    };
    let in_window = marks_of([official(Ts(at(1).0 + 30_000_000))]);
    let retro = evaluate(&first.book, &state, qty(8), &in_window, at(2))?;
    let stop = retro.fill.ok_or("S3 inside the window shows the breach")?;
    assert_eq!(
        (stop.basis, stop.fill.late, stop.fill.px),
        (JudgeBasis::MarkOfficial, true, px(9_795))
    );
    assert_eq!(
        stop.fill.filled_at,
        at(1),
        "stamped at the breached minute's close"
    );
    let again = evaluate(&retro.book, &state, qty(8), &in_window, at(3))?;
    assert_eq!(again.fill, None, "one fill per (campaign, stop_version)");

    let too_late = marks_of([official(Ts(at(2).0 + 1_000_000))]);
    let missed = evaluate(&first.book, &state, qty(8), &too_late, at(3))?;
    assert_eq!(
        missed.fill, None,
        "S3 after close + 60 s does not reopen the minute"
    );
    Ok(())
}

#[test]
fn t129_four_source_outage_fills_from_the_first_recovered_source_and_never_refills() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let empty = BTreeMap::new();
    let early = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        &state,
        qty(8),
        &empty,
        at(2),
    )?;
    assert_eq!(
        early.unavailable,
        vec![at(0)],
        "minute 0 past close + 60 s; minute 1 still waits"
    );
    let outage = evaluate(&early.book, &state, qty(8), &empty, at(10))?;
    assert_eq!(outage.unavailable, (1..=8).map(at).collect::<Vec<_>>());
    assert_eq!(outage.fill, None);

    // S4 recovers first for all eleven minutes; minute 4 breached E.
    let last = |minute: i64| MarkMinute {
        last: Some(mark(if minute == 4 {
            [9_850, 9_860, 9_700, 9_720]
        } else {
            QUIET
        })),
        ..empty_minute(minute)
    };
    let recovered = marks_of((0..=10).map(last));
    let backfill = evaluate(&outage.book, &state, qty(8), &recovered, at(11))?;
    let stop = backfill
        .fill
        .ok_or("backlog judged in order finds minute 4")?;
    assert_eq!(stop.minute_open, at(4));
    assert_eq!(
        (stop.basis, stop.fill.late, stop.fill.px),
        (JudgeBasis::Last1m, true, px(9_795))
    );
    assert_eq!(stop.basis.mark_source(), MarkSource::Last1m);

    // S3 recovers later and, inside minute 10's window, shows a breach there too: no second fill
    // for the same stop version, even before the runtime applied the first fill to the inventory.
    let official = |minute: i64| MarkMinute {
        official: Some(OfficialMark {
            bar: mark(if minute == 10 {
                [9_820, 9_830, 9_700, 9_710]
            } else {
                QUIET
            }),
            received_at: Ts(at(11).0 + 10_000_000),
        }),
        ..last(minute)
    };
    let later = evaluate(
        &backfill.book,
        &state,
        qty(8),
        &marks_of((0..=11).map(official)),
        at(12),
    )?;
    assert_eq!(later.fill, None);
    Ok(())
}

#[test]
fn t47_a_backlog_recovered_after_the_outage_fills_at_the_replay_price() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    // Archive S3 of minutes 0..=3; minute 1 gaps below E_rt.
    let archive = |minute: i64, received_at: Ts| MarkMinute {
        official: Some(OfficialMark {
            bar: mark(if minute == 1 {
                [9_780, 9_790, 9_710, 9_730]
            } else {
                QUIET
            }),
            received_at,
        }),
        ..empty_minute(minute)
    };
    let mut replay_book = ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?;
    let mut replay_fill = None;
    for boundary in 1..=4 {
        let marks = marks_of((0..boundary).map(|minute| archive(minute, at(minute + 1))));
        let eval = evaluate(&replay_book, &state, qty(8), &marks, at(boundary))?;
        replay_fill = replay_fill.or(eval.fill);
        replay_book = eval.book;
    }
    // Live: WS 0 and REST timeouts until the S3 backfill arrives at minute 4.
    let mut live_book = ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?;
    for boundary in 1..=3 {
        let eval = evaluate(&live_book, &state, qty(8), &BTreeMap::new(), at(boundary))?;
        assert_eq!(eval.fill, None);
        live_book = eval.book;
    }
    let backfill = marks_of((0..=3).map(|minute| archive(minute, at(4))));
    let live = evaluate(&live_book, &state, qty(8), &backfill, at(4))?;
    let (live, replay) = (
        live.fill.ok_or("live retro fill")?,
        replay_fill.ok_or("replay fill")?,
    );
    assert_eq!(live.fill.px, px(9_775), "gap: min(98.00, 97.80) − 0.05");
    assert_eq!(
        (live.fill.px, live.minute_open),
        (replay.fill.px, replay.minute_open)
    );
    assert!(live.fill.late && !replay.fill.late && live.beyond_stop);
    Ok(())
}

fn run_t130_boundary(state: &ProtectionState) -> Fallible<(ProtectionEval, Vec<EffectVerdict>)> {
    let marks = marks_of([MarkMinute {
        ws: Some(mark([9_900, 9_910, 9_700, 9_720])),
        ..empty_minute(0)
    }]);
    // Step ③: the stop fills first.
    let eval = evaluate(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        state,
        qty(8),
        &marks,
        at(1),
    )?;
    let filled = eval.fill.map_or(Qty(0), |stop| stop.fill.qty);
    // Step ⑨ decided R6 (close beyond S_close) on the same boundary; step ⑩ applies it.
    let exposures = BTreeMap::from([(
        CAMPAIGN,
        CampaignExposure {
            symbol: Symbol::BTC,
            side: Side::Long,
            inventory: qty(8).checked_sub(filled)?,
            realtime_stop: state.realtime_stop,
        },
    )]);
    let clear = authority(2, KillMode::Clear)?;
    let ctx = EffectContext {
        authority: &clear,
        budgets: &BTreeMap::new(),
        exposures: &exposures,
        now: at(1),
    };
    let r6 = reduce_intent(CAMPAIGN, Side::Long, 8, at(1))?;
    let verdicts = effect_gate(
        vec![EffectRequest::Reduce { order: r6 }],
        &ctx,
        &mut SpentIntents::new(),
    );
    Ok((eval, verdicts))
}

#[test]
fn t130_same_boundary_stop_fills_first_and_the_close_rule_meets_zero_inventory() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let (eval, verdicts) = run_t130_boundary(&state)?;
    assert_eq!(eval.fill.map(|stop| stop.fill.qty), Some(qty(8)));
    assert_eq!(verdicts.len(), 1);
    assert_eq!(
        verdicts[0].outcome,
        EffectOutcome::NoOp(NoOpReason::NoInventory)
    );
    // Same inputs, same decisions (replay hash input identical).
    assert_eq!(run_t130_boundary(&state)?, (eval, verdicts));
    Ok(())
}

#[test]
fn a_source_change_is_recorded_only_after_sixty_seconds_of_persistence() -> TestResult {
    let tracker = MarkSourceTracker::default();
    let observe = |tracker: &MarkSourceTracker, source, minute| {
        tracker.update(Symbol::BTC, Some(source), at(minute), &POLICY)
    };
    let (tracker, first) = observe(&tracker, MarkSource::MarkWs, 0)?;
    assert_eq!(first.map(|change| change.to), Some(MarkSource::MarkWs));
    let (tracker, flap) = observe(&tracker, MarkSource::MarkSampled, 1)?;
    assert_eq!(flap, None);
    let (tracker, back) = observe(&tracker, MarkSource::MarkWs, 2)?;
    assert_eq!(back, None, "S1 returned within 60 s: nothing recorded");
    let (tracker, none) = tracker.update(Symbol::BTC, None, at(3), &POLICY)?;
    assert_eq!(none, None);
    let (tracker, start) = observe(&tracker, MarkSource::MarkSampled, 4)?;
    assert_eq!(start, None);
    let (_, change) = observe(&tracker, MarkSource::MarkSampled, 5)?;
    assert_eq!(
        change,
        Some(ProtectionSourceChanged {
            symbol: Symbol::BTC,
            from: Some(MarkSource::MarkWs),
            to: MarkSource::MarkSampled,
            at: at(5),
        })
    );
    Ok(())
}

#[test]
fn a_recovered_backlog_minute_is_judged_with_the_line_in_force_at_that_minute() -> TestResult {
    let v1 = protection_state(Side::Long, px(9_800))?;
    let book = ProtectionBook::open(CAMPAIGN, at(0), v1.realtime_stop)?;
    // Minutes 0 and 1 are never evaluated live; E_rt is re-armed to v2 97.00 from at(2).
    let v2_line = StopLine {
        px: px(9_700),
        version: 2,
    };
    let v2 = ProtectionState::try_from(ProtectionStateFields {
        realtime_stop: v2_line,
        ..v1.into_fields()
    })?;
    let history = [StopLineAt {
        effective_from: at(2),
        line: v2_line,
    }];
    let marks = marks_of([
        MarkMinute {
            ws: Some(mark([9_850, 9_860, 9_750, 9_780])),
            ..empty_minute(0)
        },
        MarkMinute {
            ws: Some(mark(QUIET)),
            ..empty_minute(1)
        },
    ]);
    let input = ProtectionInput {
        state: &v2,
        line_history: &history,
        inventory: qty(8),
        inventory_history: &BTreeMap::from([(at(0), qty(8))]),
        qty_step: Qty(1),
        marks: &marks,
        decision_at: at(2),
        slip: px(5),
        tick: TICK,
        fees: &FEES,
    };
    let eval = protection_eval(&book, &input, &POLICY)?;
    let stop = eval
        .fill
        .ok_or("minute 0 breached the 98.00 line in force then")?;
    assert_eq!((stop.stop.version, stop.minute_open), (1, at(0)));
    assert_eq!(
        stop.fill.intent_hash,
        compute_protection_fill_key(CAMPAIGN, 1)?
    );
    assert_eq!((stop.fill.px, stop.fill.late), (px(9_795), true));
    Ok(())
}

#[test]
fn an_outage_beyond_the_backlog_bound_evicts_the_oldest_minutes_and_surfaces_them() -> TestResult {
    let state = protection_state(Side::Long, px(9_800))?;
    let policy = ProtectionPolicy {
        max_backlog_minutes: 3,
        ..POLICY
    };
    let empty = BTreeMap::new();
    let run = |book: &ProtectionBook, decision_at| -> Fallible<ProtectionEval> {
        let input = ProtectionInput {
            state: &state,
            line_history: &[],
            inventory: qty(8),
            inventory_history: &BTreeMap::from([(at(0), qty(8))]),
            qty_step: Qty(1),
            marks: &empty,
            decision_at,
            slip: px(5),
            tick: TICK,
            fees: &FEES,
        };
        Ok(protection_eval(book, &input, &policy)?)
    };
    let first = run(
        &ProtectionBook::open(CAMPAIGN, at(0), state.realtime_stop)?,
        at(5),
    )?;
    assert_eq!(
        first.evicted,
        Some(BacklogEviction {
            first_open: at(0),
            last_open: at(1),
            minutes: 2
        })
    );
    assert_eq!(
        (first.book.unjudged(), first.book.evicted_minutes()),
        (3, 2)
    );
    let next = run(&first.book, at(6))?;
    assert_eq!(
        next.evicted,
        Some(BacklogEviction {
            first_open: at(2),
            last_open: at(2),
            minutes: 1
        })
    );
    assert_eq!((next.book.unjudged(), next.book.evicted_minutes()), (3, 3));
    Ok(())
}
