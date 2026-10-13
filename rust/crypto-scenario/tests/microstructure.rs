//! Microstructure features, 1m rollups and SCOUT routing under capability gaps (STRATEGY §3 OBS-07;
//! §5 SC-CORE 「창·결손에서의 진입」 · SC-* 보조 증거; PLAN I28 C60-01 · C60-02, T03c · T42 · T136).
//! Zone `[100, 101]`, A_s 2.0, 1H cards from `trigger_fixture`; rollup windows shortened to a flow
//! window of 4 and a recent window of 2 minutes so fixtures stay small.
mod micro_fixture;
mod trigger_fixture;

use crypto_domain::capability::CapabilityState;
use crypto_domain::level::{ApproachSide, LevelEventKind};
use crypto_domain::num::{E8, Ts};
use crypto_domain::scenario::{CardVariant, EntryStage, ScenarioLifecycle, ZoneBand};
use crypto_domain::shadow::FillArm;
use crypto_domain::time::Tf;
use crypto_domain::trigger::TriggerEventKind;
use crypto_scenario::evidence::EvidenceVerdict;
use crypto_scenario::intent::BestQuote;
use crypto_scenario::micro::{
    AggIdRange, BookMinute, BookMinuteStats, BookRollup1m, BookTop, FeatureState, MicroFeature,
    MicroInputs, MicroSilence, NotReady, OfiRollupBuilder, OneMinuteBars, ScoutTiming,
    StagePricing, TakerTotals, TapeMinute, TradeMinuteStats, TradeRollup1m, ZoneDefense,
    compute_cvd, compute_ofi, compute_ofi_increment, compute_taker_totals, compute_zone_defense,
    evaluate_scout_route, evaluate_sweep, split_micro_evidence,
};
use crypto_scenario::tags::evaluate_readiness;
use crypto_scenario::trigger::NoTrigger;
use micro_fixture::*;
use trigger_fixture::*;

/// OFI increment = Cont · Kukanov · Stoikov level-1 imbalance: a growing bid queue adds, a bid
/// price drop removes the old queue, an ask price lift adds the old ask queue.
#[test]
fn ofi_increment_follows_the_level_one_order_flow_imbalance() {
    let previous = BookTop {
        bid_qty: qty(2),
        ask_qty: qty(3),
        ..top("100", "100.1", 10)
    };
    let grown = BookTop {
        bid_qty: qty(5),
        ..previous
    };
    let bid_dropped = BookTop {
        bid: p("99.9"),
        bid_qty: qty(4),
        ..previous
    };
    let ask_lifted = BookTop {
        ask: p("100.2"),
        ask_qty: qty(1),
        ..previous
    };
    let e8 = i128::from(E8);
    assert_eq!(compute_ofi_increment(&previous, &grown), 3 * e8);
    assert_eq!(compute_ofi_increment(&previous, &bid_dropped), -2 * e8);
    assert_eq!(compute_ofi_increment(&previous, &ask_lifted), 3 * e8);
}

/// OFI is a 1m rollup with no per-revision output: revisions inside a minute return nothing, a
/// revision in a later minute seals the earlier ones (a quiet coherent minute is a real zero-OFI
/// minute), and the same revisions give the same minutes whatever the seal schedule.
#[test]
fn ofi_rollup_emits_only_sealed_minutes_and_is_deterministic() -> TestResult {
    let (tops, revisions) = quiet_minute_revisions();
    let mut builder = OfiRollupBuilder::default();
    let mut outputs = Vec::new();
    for rev in &revisions {
        outputs.push(builder.apply_revision(rev)?);
    }
    let counts: Vec<usize> = outputs.iter().map(Vec::len).collect();
    assert_eq!(counts, vec![0, 0, 1, 0, 0, 2]);
    let sealed: Vec<BookRollup1m> = outputs.into_iter().flatten().collect();

    // The snapshot's minute is partial.
    assert_eq!(sealed[0].open_time, at(0));
    assert_eq!(sealed[0].minute, BookMinute::Gapped);
    let expected_ofi = compute_ofi_increment(&tops[1], &tops[2])
        + compute_ofi_increment(&tops[2], &tops[3])
        + compute_ofi_increment(&tops[3], &tops[4]);
    assert_eq!(
        sealed[1].minute,
        BookMinute::Coherent(BookMinuteStats {
            ofi_e8: expected_ofi,
            revisions: 3,
            last_update_id: 104,
            close: tops[4],
            bid_low: p("99.98"),
            ask_high: p("100.1"),
        })
    );
    assert_eq!(sealed[1].available_at, second(3, 1));
    assert_eq!(
        sealed[2].minute,
        BookMinute::Coherent(BookMinuteStats {
            ofi_e8: 0,
            revisions: 0,
            last_update_id: 104,
            close: tops[4],
            bid_low: tops[4].bid,
            ask_high: tops[4].ask,
        })
    );

    let mut barrier_builder = OfiRollupBuilder::default();
    let mut barrier_sealed = Vec::new();
    for rev in &revisions {
        barrier_sealed.extend(barrier_builder.seal_through(rev.event_time)?);
        barrier_sealed.extend(barrier_builder.apply_revision(rev)?);
    }
    let content = |rollups: &[BookRollup1m]| -> Vec<(Ts, BookMinute)> {
        rollups
            .iter()
            .map(|rollup| (rollup.open_time, rollup.minute))
            .collect()
    };
    assert_eq!(content(&barrier_sealed), content(&sealed));
    Ok(())
}

/// T03c: a sequence gap makes the book features not READY — the gap minute GAPPED, then RECOVERING
/// until a snapshot, whose own minute is GAPPED — and diffs received while recovering never enter
/// OFI. READY returns once the whole window is coherent, and every book value is one revision's.
#[test]
fn t03c_sequence_gap_keeps_book_features_not_ready_until_a_coherent_window() -> TestResult {
    let (revisions, base, recovered) = gap_recovery_revisions();
    let books = seal_at_barriers(&revisions, at(12))?;
    let trades: Vec<TradeRollup1m> = (0..12).map(|minute| trade_minute(minute, 1, 1)).collect();

    let ofi_at = |minute: i64| -> Fallible<Option<NotReady>> {
        Ok(state_of(compute_ofi(
            &inputs_at(minute, &trades, &books),
            &small(),
        )?))
    };
    let zone = ZoneBand {
        lo: p("100"),
        hi: p("101"),
    };
    let defense_at = |minute: i64| -> Fallible<FeatureState<ZoneDefense>> {
        Ok(compute_zone_defense(
            &inputs_at(minute, &trades, &books),
            zone,
            ApproachSide::Above,
            &small(),
        )?)
    };
    assert_eq!(ofi_at(5)?, None);
    assert_eq!(ofi_at(6)?, Some(NotReady::Gapped));
    assert_eq!(state_of(defense_at(6)?), Some(NotReady::Gapped));
    assert_eq!(ofi_at(7)?, Some(NotReady::Recovering));
    assert_eq!(state_of(defense_at(7)?), Some(NotReady::Recovering));
    assert_eq!(ofi_at(8)?, Some(NotReady::Gapped));
    assert_eq!(ofi_at(11)?, Some(NotReady::Gapped));
    assert_eq!(ofi_at(12)?, None);

    // Minute 8 OFI chains onto diff 31 (the snapshot's chain), not onto the recovering diffs.
    let minute_8 = books.iter().find(|rollup| rollup.open_time == at(8));
    let expected = compute_ofi_increment(&base, &recovered);
    assert!(matches!(
        minute_8.map(|rollup| rollup.minute),
        Some(BookMinute::Coherent(stats)) if stats.ofi_e8 == expected
    ));

    let FeatureState::Ready(defense) = defense_at(12)? else {
        return Err("zone defense READY after a coherent window".into());
    };
    assert_eq!((defense.last_update_id, defense.depth_end), (35, qty(14)));

    // The capability registry's RECOVERING wins over coherent rollups.
    let mut recovering = inputs_at(12, &trades, &books);
    recovering.book = CapabilityState::Recovering;
    let state = state_of(compute_ofi(&recovering, &small())?);
    assert_eq!(state, Some(NotReady::Recovering));
    Ok(())
}

/// CVD and taker totals are READY only on a complete, contiguous, current tape: MISSING capability
/// or short history → MISSING, an old newest minute → STALE, a hole / gapped minute / aggTrade id
/// jump → GAPPED.
#[test]
fn flow_features_need_a_complete_contiguous_current_tape() -> TestResult {
    let tape: Vec<TradeRollup1m> = (0..4).map(|minute| trade_minute(minute, 2, 1)).collect();
    let cvd_state = |inputs: MicroInputs<'_>| -> Fallible<Option<NotReady>> {
        Ok(state_of(compute_cvd(&inputs, &small())?))
    };
    assert_eq!(cvd_state(inputs_at(4, &tape, &[]))?, None);
    assert_eq!(
        compute_taker_totals(&inputs_at(4, &tape, &[]), &small())?,
        FeatureState::Ready(TakerTotals {
            taker_buy: vol(8),
            taker_sell: vol(4),
        })
    );

    let mut no_capability = inputs_at(4, &tape, &[]);
    no_capability.trade = MISSING;
    assert_eq!(cvd_state(no_capability)?, Some(NotReady::Missing));
    assert_eq!(
        cvd_state(inputs_at(4, &tape[1..], &[]))?,
        Some(NotReady::Missing)
    );
    assert_eq!(cvd_state(inputs_at(5, &tape, &[]))?, Some(NotReady::Stale));

    let mut late = tape.clone();
    late[3].available_at = second(4, 1);
    assert_eq!(cvd_state(inputs_at(4, &late, &[]))?, Some(NotReady::Stale));

    let holed = [tape[0], tape[1], tape[3]];
    assert_eq!(
        cvd_state(inputs_at(4, &holed, &[]))?,
        Some(NotReady::Gapped)
    );
    let mut gapped = tape.clone();
    gapped[2].tape = TapeMinute::Gapped;
    assert_eq!(
        cvd_state(inputs_at(4, &gapped, &[]))?,
        Some(NotReady::Gapped)
    );
    let mut jumped = tape.clone();
    jumped[2] = TradeRollup1m {
        tape: TapeMinute::Complete(TradeMinuteStats {
            taker_buy: vol(2),
            taker_sell: vol(1),
            agg_ids: Some(AggIdRange { first: 5, last: 5 }),
        }),
        ..tape[2]
    };
    assert_eq!(
        cvd_state(inputs_at(4, &jumped, &[]))?,
        Some(NotReady::Gapped)
    );

    Ok(())
}

/// The capability registry is read before the tape: RECOVERING / CONFLICTED / STALE on a complete
/// tape still give RECOVERING / DEGRADED / STALE.
#[test]
fn flow_features_take_the_capability_state_first() -> TestResult {
    let tape: Vec<TradeRollup1m> = (0..4).map(|minute| trade_minute(minute, 2, 1)).collect();
    for (capability, expected) in [
        (CapabilityState::Recovering, NotReady::Recovering),
        (CapabilityState::Conflicted, NotReady::Degraded),
        (CapabilityState::Stale, NotReady::Stale),
    ] {
        let mut inputs = inputs_at(4, &tape, &[]);
        inputs.trade = capability;
        assert_eq!(state_of(compute_cvd(&inputs, &small())?), Some(expected));
    }
    Ok(())
}

/// Evidence items follow the card side: at a support test with a CVD and OFI turn up, taker buy
/// dominance, sells absorbed beyond the displayed bid depth, the bid re-posted and a 1m sweep
/// reclaim, an SB (long) card files all six as supporting and an SX (short) card as conflicting.
#[test]
fn micro_evidence_items_follow_the_card_side() -> TestResult {
    let (trades, books) = support_test();
    let long = support_evidence(CardVariant::SbR, &trades, &books)?;
    let lists = split_micro_evidence(&long);
    assert_eq!(lists.supporting.len(), 6, "{:?}", verdicts(&long));
    assert_eq!(item(&long, MicroFeature::Reload)?.book_revision, Some(66));

    let short = support_evidence(CardVariant::SxA, &trades, &books)?;
    let lists = split_micro_evidence(&short);
    assert_eq!(lists.conflicting.len(), 6, "{:?}", verdicts(&short));
    Ok(())
}

/// Silence is a reading, not a gap: no reversal, too little traded into the bid for absorption
/// (7 < depth 10) but enough for a reload hit (≥ 5) with the bid re-posted; no dominance with the
/// depth not re-posted; a bid that closed through lo (NOT_HELD).
#[test]
fn micro_evidence_silences_are_readings_not_gaps() -> TestResult {
    let (mut trades, mut books) = support_test();
    let sides = [(3, 1), (3, 1), (5, 4), (4, 3)];
    for ((trade, minute), (buy, sell)) in trades.iter_mut().zip(63..).zip(sides) {
        *trade = trade_minute(minute, buy, sell);
    }
    let items = support_evidence(CardVariant::SbR, &trades, &books)?;
    assert_eq!(
        silence(&items, MicroFeature::Cvd)?,
        Some(MicroSilence::NoReversal)
    );
    assert_eq!(
        verdict(&items, MicroFeature::TakerShare)?,
        EvidenceVerdict::Supporting
    );
    let absorption = silence(&items, MicroFeature::Absorption)?;
    assert_eq!(absorption, Some(MicroSilence::BelowThreshold));
    assert_eq!(
        verdict(&items, MicroFeature::Reload)?,
        EvidenceVerdict::Supporting
    );

    books[3] = book_minute(66, 4, top("100.18", "100.2", 8), "100");
    let sides = [(2, 2), (2, 2), (5, 5), (5, 5)];
    for ((trade, minute), (buy, sell)) in trades.iter_mut().zip(63..).zip(sides) {
        *trade = trade_minute(minute, buy, sell);
    }
    let items = support_evidence(CardVariant::SbR, &trades, &books)?;
    let taker = silence(&items, MicroFeature::TakerShare)?;
    assert_eq!(taker, Some(MicroSilence::NoDominance));
    assert_eq!(
        silence(&items, MicroFeature::Reload)?,
        Some(MicroSilence::NotRefilled)
    );

    books[3] = book_minute(66, 4, top("99.9", "99.92", 12), "99.9");
    let items = support_evidence(CardVariant::SbR, &support_test().0, &books)?;
    let absorption = silence(&items, MicroFeature::Absorption)?;
    assert_eq!(absorption, Some(MicroSilence::NotHeld));
    Ok(())
}

/// The window's start minute closes below lo: the zone is resistance above price and the asks are
/// tested; buyers lifting more than the displayed ask depth while price stays under hi = sellers
/// absorbing, which conflicts with a long card.
#[test]
fn tested_ask_side_below_the_zone_turns_absorption_against_a_long_card() -> TestResult {
    let (trades, mut books) = support_test();
    books[1] = book_minute(64, -5, top("99.8", "99.82", 10), "99.8");
    books[2] = book_minute(65, 4, top("99.95", "100", 7), "99.95");
    books[3] = book_minute(66, 4, top("99.9", "100.2", 12), "99.9");
    let items = support_evidence(CardVariant::SbR, &trades, &books)?;
    assert_eq!(
        verdict(&items, MicroFeature::Absorption)?,
        EvidenceVerdict::Conflicting
    );
    Ok(())
}

/// Absorption / reload pair book and trade minutes by `open_time`: when the trade rollup lags the
/// book by one minute (01:06 not yet available, or absent with 01:02 in its place) the reading is
/// STALE, never 01:04–01:05 trades paired with 01:05–01:06 book minutes.
#[test]
fn zone_defense_never_pairs_a_lagging_trade_minute_with_the_book() -> TestResult {
    let (trades, books) = support_test();
    let zone = ZoneBand {
        lo: p("100"),
        hi: p("101"),
    };
    let defense = |trades: &[TradeRollup1m]| -> Fallible<Option<NotReady>> {
        let inputs = inputs_at(67, trades, &books);
        Ok(state_of(compute_zone_defense(
            &inputs,
            zone,
            ApproachSide::Above,
            &small(),
        )?))
    };
    assert_eq!(defense(&trades)?, None);
    let mut late = trades.clone();
    late[3].available_at = second(67, 30);
    assert_eq!(defense(&late)?, Some(NotReady::Stale));
    let shifted = [trade_minute(62, 1, 3), trades[0], trades[1], trades[2]];
    assert_eq!(defense(&shifted)?, Some(NotReady::Stale));
    Ok(())
}

/// H1 tier (BOOK MISSING, aggTrades MISSING): the five book / flow items are UNKNOWN with
/// MISSING — kept in the unknown list, never a neutral SILENT — while the 1m sweep still reads.
#[test]
fn h1_tier_leaves_book_and_flow_evidence_unknown() -> TestResult {
    let bars = sweep_bars()?;
    let inputs = MicroInputs {
        decision_at: at(67),
        trade: MISSING,
        book: MISSING,
        trades: &[],
        books: &[],
    };
    let items = micro_evidence(
        &card(CardVariant::SbR)?,
        &inputs,
        OneMinuteBars {
            state: READY,
            bars: &bars,
        },
    )?;
    let lists = split_micro_evidence(&items);
    assert_eq!(lists.unknown.len(), 5);
    assert!(
        lists
            .unknown
            .iter()
            .all(|item| item.not_ready == Some(NotReady::Missing))
    );
    assert!(lists.silent.is_empty());
    assert_eq!(
        item(&items, MicroFeature::Sweep1m)?.verdict,
        EvidenceVerdict::Supporting
    );
    Ok(())
}

/// The 1m sweep feature is the trigger grammar's SWEEP_RECLAIM (same bar as the SB-R SCOUT hit);
/// OHLCV_1M not READY → its state, bars not reaching the decision minute → STALE, a reclaim on the
/// 6th bar → READY with no sweep.
#[test]
fn sweep_feature_is_the_trigger_grammar_sweep() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let [m1, m5, m15] = sweep_feed()?;
    let feature = evaluate_sweep(&ctx, READY, &m1, at(67), &policy())?;
    let hit = expect_hit(scout(&ctx, 67, ready(&m1), ready(&m5), ready(&m15)))?;
    let FeatureState::Ready(Some(sweep)) = feature else {
        return Err(format!("expected a sweep, got {feature:?}").into());
    };
    assert_eq!(
        (sweep.kind, sweep.bar, sweep.available_at),
        (hit.event.event, hit.event.bar_ref, hit.event.available_at)
    );
    assert_eq!(sweep.kind, TriggerEventKind::SweepReclaim);

    let gapped = evaluate_sweep(&ctx, CapabilityState::Gapped, &m1, at(67), &policy())?;
    assert_eq!(gapped, FeatureState::NotReady(NotReady::Gapped));
    let stale = evaluate_sweep(&ctx, READY, &m1, at(69), &policy())?;
    assert_eq!(stale, FeatureState::NotReady(NotReady::Stale));

    let mut late = m1[..4].to_vec();
    late.push(bar(Tf::M1, 66, ("100", "100.05", "100", "100"))?);
    late.push(bar(Tf::M1, 67, ("100", "100.3", "100", "100.2"))?);
    assert_eq!(
        evaluate_sweep(&ctx, READY, &late, at(68), &policy())?,
        FeatureState::Ready(None)
    );
    Ok(())
}

/// T42: the 1m gap and the BOOK gap degrade independently. 1m MISSING (BOOK READY): the 1m sweep
/// cannot qualify, a 5m R(bar) does, and the stage still pegs to the book with all three fill arms.
/// BOOK MISSING (1m READY): the 1m SWEEP_RECLAIM SCOUT qualifies, the stage is a fixed edge price
/// `min(cap, p*)` and only the TOB and trade-through arms fill.
#[test]
fn t42_one_minute_gap_and_book_gap_degrade_independently() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let sweep = sweep_feed()?;
    let reject = reject_feed()?;

    let no_1m = evaluate_scout_route(&caps(MISSING, READY, READY, READY), READY);
    assert_eq!(
        (no_1m.scout, no_1m.pricing),
        (ScoutTiming::FiveMinuteOnly, StagePricing::PegToBest)
    );
    assert_eq!(
        no_1m.fill_arms,
        arms(&[FillArm::Tob, FillArm::TradeThrough, FillArm::Queue])
    );
    let reason = expect_none(routed_scout(&ctx, &no_1m, 67, as_slices(&sweep)))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);
    let hit = expect_hit(routed_scout(&ctx, &no_1m, 70, as_slices(&reject)))?;
    assert_eq!(hit.event.event, TriggerEventKind::Reject);
    assert_eq!(
        posted(routed_intent(&ctx, &hit, &no_1m, "101.5")?)?,
        (true, p("101.2"))
    );

    let no_book = evaluate_scout_route(&caps(READY, READY, READY, MISSING), READY);
    assert_eq!(
        (no_book.scout, no_book.pricing),
        (ScoutTiming::OneMinuteAndFiveMinute, StagePricing::FixedEdge)
    );
    assert_eq!(
        no_book.fill_arms,
        arms(&[FillArm::Tob, FillArm::TradeThrough])
    );
    let hit = expect_hit(routed_scout(&ctx, &no_book, 67, as_slices(&sweep)))?;
    assert_eq!(hit.event.event, TriggerEventKind::SweepReclaim);
    // cap = hi + 0.15·A_s = 101.3 < p* 101.5; no peg to the 101.2 bid.
    assert_eq!(
        posted(routed_intent(&ctx, &hit, &no_book, "101.5")?)?,
        (false, p("101.3"))
    );
    Ok(())
}

/// T136: 1m and BOOK both MISSING — SCOUT reads 5m events only (the 1m sweep is blocked, the 5m
/// R(bar) qualifies) at a fixed edge price with TOB / trade-through fills.
#[test]
fn t136_both_missing_scout_is_5m_only_at_a_fixed_edge_price() -> TestResult {
    let ctx = card(CardVariant::SbR)?;
    let route = evaluate_scout_route(&caps(MISSING, READY, READY, MISSING), READY);
    assert_eq!(
        (route.scout, route.pricing),
        (ScoutTiming::FiveMinuteOnly, StagePricing::FixedEdge)
    );
    assert_eq!(
        route.fill_arms,
        arms(&[FillArm::Tob, FillArm::TradeThrough])
    );
    let reason = expect_none(routed_scout(&ctx, &route, 67, as_slices(&sweep_feed()?)))?;
    assert_eq!(reason, NoTrigger::NoQualifyingEvent);
    let hit = expect_hit(routed_scout(&ctx, &route, 70, as_slices(&reject_feed()?)))?;
    assert_eq!(hit.event.event, TriggerEventKind::Reject);
    assert_eq!(
        posted(routed_intent(&ctx, &hit, &route, "101.1")?)?,
        (false, p("101.1"))
    );
    Ok(())
}

/// T42 · T136: CONVICTION 25% is evaluated normally when 1m, BOOK or both are MISSING — the sTF
/// new HL qualifies and the stage posts (fixed at `min(build_zone_hi, p*)` without a book).
#[test]
fn conviction_is_evaluated_normally_in_every_missing_case() -> TestResult {
    let mut ctx = card(CardVariant::SbR)?;
    ctx.lifecycle = ScenarioLifecycle::Triggered;
    ctx.triggered_at = Some(at(360));
    let stf = conviction_stf_bars()?;
    for (m1, book, pegged) in [
        (MISSING, READY, true),
        (READY, MISSING, false),
        (MISSING, MISSING, false),
    ] {
        let route = evaluate_scout_route(&caps(m1, READY, READY, book), READY);
        let mut feed = feed(
            routed(route.m1, &[]),
            routed(route.m5, &[]),
            routed(route.m15, &[]),
        );
        feed.stf = ready(&stf);
        let hit = expect_hit(qualify(
            &ctx,
            EntryStage::Conviction,
            &inputs(at(480), feed),
        ))?;
        assert_eq!(hit.event.event, TriggerEventKind::NewSwingConfirmed);
        // The zone-capped arm (v59/v60, `ConfirmationPricing::Zone`) keeps this test's meaning.
        let zone = routed_intent_with(&ctx, &hit, &route, "101.8", &zone_policy())?;
        let (peg, limit) = posted(zone)?;
        assert_eq!(peg, pegged);
        // Pegged: min(bid 101.2, 102, 101.8); fixed: min(build zone hi 102, p* 101.8).
        assert_eq!(limit, if pegged { p("101.2") } else { p("101.8") });
        // D-57 ② (v61 default, Touch): with a book CONVICTION rests at the bid itself; without a
        // book and without a last close there is no touch, so the intent is refused as input.
        let touch = routed_intent(&ctx, &hit, &route, "101.8");
        if pegged {
            assert_eq!(posted(touch?)?, (true, p("101.2")));
        } else {
            assert!(touch.is_err());
        }
    }
    Ok(())
}

/// 15m or 5m not READY: no SCOUT, CONFIRMATION first — the route, the book's readiness and the
/// trigger grammar agree, and CONFIRMATION still qualifies on the TRIGGERED event.
#[test]
fn gapped_15m_or_5m_route_starts_at_confirmation() -> TestResult {
    let [m1, m5, m15] = rb_feed_bars()?;
    let rb = card(CardVariant::RbR)?;
    for symbol_caps in [
        caps(READY, READY, CapabilityState::Gapped, READY),
        caps(READY, CapabilityState::Stale, READY, READY),
    ] {
        let route = evaluate_scout_route(&symbol_caps, READY);
        assert_eq!(route.scout, ScoutTiming::ConfirmationFirst);
        assert_eq!(
            evaluate_readiness(&symbol_caps).map(|r| r.scout_triggers),
            Ok(false)
        );
        let reason = expect_none(routed_scout(&rb, &route, 79, [&m1, &m5, &m15]))?;
        assert_eq!(reason, NoTrigger::ScoutFeedGapped);
    }
    let mut sb = card(CardVariant::SbR)?;
    sb.lifecycle = ScenarioLifecycle::Triggered;
    let held = level_event(LevelEventKind::LevelHeld, 60)?;
    let hit = expect_hit(qualify(&sb, EntryStage::Confirmation, &with_event(&held)))?;
    assert_eq!(hit.stage, EntryStage::Confirmation);
    Ok(())
}

/// The queue arm needs BOOK and aggTrades READY (EXEC-00 "큐 모형(aggTrades READY 구간만)"); a
/// RECOVERING book (T03) prices a fixed edge and drops any quote it still shows.
#[test]
fn queue_arm_needs_book_and_aggtrades_ready() {
    let all = caps(READY, READY, READY, READY);
    assert!(
        evaluate_scout_route(&all, READY)
            .fill_arms
            .contains(&FillArm::Queue)
    );
    let no_tape = evaluate_scout_route(&all, MISSING);
    assert_eq!(
        no_tape.fill_arms,
        arms(&[FillArm::Tob, FillArm::TradeThrough])
    );
    assert_eq!(no_tape.pricing, StagePricing::PegToBest);

    let recovering = evaluate_scout_route(
        &caps(READY, READY, READY, CapabilityState::Recovering),
        READY,
    );
    assert_eq!(recovering.pricing, StagePricing::FixedEdge);
    let quote = Some(BestQuote {
        bid: p("100.9"),
        ask: p("100.91"),
    });
    assert_eq!(recovering.stage_quote(quote), None);
    assert_eq!(
        recovering.fill_arms,
        arms(&[FillArm::Tob, FillArm::TradeThrough])
    );
}
