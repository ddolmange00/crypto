//! C40-01~05: the level state machine (STRATEGY §3 OBS-05 rows L01~L21, 종가 대역 · 형태 ·
//! 히스테리시스 · 멱등성; counterexamples T30 T33 T34 T50~T58 T61 T94 T95 T107 T108).
//!
//! `every_row_is_reached_for_both_approach_sides` drives each row from a hand-built track, once for
//! a = BELOW and once for the mirrored a = ABOVE twin (prices reflected through the zone centre).
//! The other tests drive an `LsmBook` bar by bar with synthetic 1m / 1H bars and view sets.
mod lsm_fixture;

use std::collections::BTreeSet;

use crypto_domain::ids::{EpisodeId, compute_lsm_touch_id};
use crypto_domain::level::{ApproachSide, HeldShape, LevelEvent, LevelEventKind, LsmPhase};
use crypto_domain::level::{LsmRow, RelativePosition, StructuralRole};
use crypto_domain::time::Tf;
use crypto_map::lsm::geometry::{CloseBand, evaluate_close_band};
use crypto_map::lsm::{LevelTrack, RangeSource, StfClose, lsm_on_1m, lsm_on_stf_close};
use crypto_map::lsm::{PinnedBar, create_pinned_track, lsm_pinned_step};
use lsm_fixture::*;

use ApproachSide::{Above, Below};
use LevelEventKind as K;

enum Input {
    Minute(Ohlc),
    Close(Ohlc),
    Gapped,
}

struct Case {
    name: &'static str,
    /// Row this case reaches (coverage).
    row: LsmRow,
    phase: LsmPhase,
    /// Previous sTF close (a = BELOW units).
    prev: i64,
    setup: fn(&mut LevelTrack),
    view_present: bool,
    input: Input,
    events: Vec<(LsmRow, LevelEventKind)>,
    after: LsmPhase,
    /// `a` is reversed after the step.
    flips: bool,
    check: fn(&LevelTrack, &[LevelEvent]) -> bool,
}

fn no_setup(_: &mut LevelTrack) {}

fn no_check(_: &LevelTrack, _: &[LevelEvent]) -> bool {
    true
}

/// a = BELOW prices; `run_case` mirrors them for a = ABOVE.
const TOUCH_1M: Ohlc = Ohlc(9990, 10010, 9985, 9995);
const LEAVE_210: Ohlc = Ohlc(9850, 9860, 9780, 9790);
const BEYOND_CLOSE: Ohlc = Ohlc(10050, 10140, 10040, 10130);
const FAR_HALF_CLOSE: Ohlc = Ohlc(10060, 10080, 10055, 10070);
const DEAD_CLOSE: Ohlc = Ohlc(10110, 10118, 10101, 10110);
const REJECT_CLOSE: Ohlc = Ohlc(9990, 10060, 9950, 9970);

fn case(name: &'static str, row: LsmRow, phase: LsmPhase, input: Input) -> Case {
    Case {
        name,
        row,
        phase,
        prev: 9900,
        setup: no_setup,
        view_present: true,
        input,
        events: Vec::new(),
        after: phase,
        flips: false,
        check: no_check,
    }
}

impl Case {
    fn emits(mut self, events: &[(LsmRow, LevelEventKind)], after: LsmPhase) -> Case {
        self.events = events.to_vec();
        self.after = after;
        self
    }
}

fn held_shape_of(events: &[LevelEvent]) -> Option<HeldShape> {
    events.iter().find_map(|event| event.held_shape)
}

fn range_cases() -> Vec<Case> {
    use LsmPhase::*;
    vec![
        case(
            "L01 IDLE: 1m close 135 from the band",
            LsmRow::L01,
            Idle,
            Input::Minute(Ohlc(9860, 9870, 9855, 9865)),
        )
        .emits(&[(LsmRow::L01, K::LevelApproach)], Approaching),
        Case {
            check: |t, _| {
                let geom = t.state.geom;
                t.state.episode_id.0 == 1
                    && geom.is_some_and(|g| g.lo == px(LO) && g.eps == px(EPS))
            },
            ..case(
                "L02 IDLE: touch emits APPROACH + TOUCH, freezes the geometry",
                LsmRow::L02,
                Idle,
                Input::Minute(TOUCH_1M),
            )
            .emits(
                &[(LsmRow::L02, K::LevelApproach), (LsmRow::L02, K::Touch)],
                Testing,
            )
        },
        case(
            "L02 APPROACHING: touch emits TOUCH",
            LsmRow::L02,
            Approaching,
            Input::Minute(TOUCH_1M),
        )
        .emits(&[(LsmRow::L02, K::Touch)], Testing),
        Case {
            setup: |t| t.progress.awaiting_departure = true,
            check: |t, _| t.progress.awaiting_departure && t.state.geom.is_none(),
            ..case(
                "G-4 IDLE: an overlay born on the price stays silent while a bar touches it",
                LsmRow::L02,
                Idle,
                Input::Minute(TOUCH_1M),
            )
        },
        Case {
            // Born guessing the far side (`a` flipped): the harness's `a` check then holds only
            // if the departure resets `a` to the side the bar left to (2026-10-19 review).
            setup: |t| {
                t.progress.awaiting_departure = true;
                t.state.a = flip(t.state.a);
            },
            check: |t, _| !t.progress.awaiting_departure,
            ..case(
                "G-4 IDLE: a bar away from the band ends the wait, still silent; the side it left to is the approach side",
                LsmRow::L01,
                Idle,
                Input::Minute(Ohlc(9860, 9870, 9855, 9865)),
            )
        },
        Case {
            setup: |t| t.progress.separated = true,
            check: |t, events| {
                t.state.retest_count == 1
                    && t.state.episode_id.0 == 2
                    && events.iter().all(|e| e.retest)
            },
            ..case(
                "L16 HELD: re-touch after separation",
                LsmRow::L16,
                Held,
                Input::Minute(TOUCH_1M),
            )
            .emits(&[(LsmRow::L16, K::Touch)], Testing)
        },
    ]
}

fn live_cases() -> Vec<Case> {
    use LsmPhase::*;
    let gap_through = Ohlc(10130, 10150, 10126, 10140);
    let gapped_break = |t: &LevelTrack, events: &[LevelEvent]| {
        let gapped = events.iter().any(|e| e.kind == K::CloseBreak && e.gapped);
        gapped && t.state.accept_count == 1 && t.state.episode_id.0 == 1
    };
    let expire = [(LsmRow::L18, K::LevelExpire)];
    vec![
        Case {
            prev: 9990,
            check: gapped_break,
            ..case(
                "L03 IDLE: GAP_THROUGH (T95)",
                LsmRow::L03,
                Idle,
                Input::Close(gap_through),
            )
            .emits(
                &[(LsmRow::L03, K::Touch), (LsmRow::L03, K::CloseBreak)],
                BrokenProv,
            )
        },
        Case {
            prev: 9990,
            check: gapped_break,
            ..case(
                "L03 APPROACHING: GAP_THROUGH",
                LsmRow::L03,
                Approaching,
                Input::Close(gap_through),
            )
            .emits(
                &[(LsmRow::L03, K::Touch), (LsmRow::L03, K::CloseBreak)],
                BrokenProv,
            )
        },
        case(
            "L04 APPROACHING: close 210 out (T57)",
            LsmRow::L04,
            Approaching,
            Input::Close(LEAVE_210),
        )
        .emits(&[(LsmRow::L04, K::LevelLeave)], Idle),
        Case {
            view_present: false,
            ..case(
                "L18 IDLE: view gone",
                LsmRow::L18,
                Idle,
                Input::Close(LEAVE_210),
            )
            .emits(&expire, Expired)
        },
        Case {
            view_present: false,
            ..case(
                "L18 APPROACHING: view gone",
                LsmRow::L18,
                Approaching,
                Input::Close(LEAVE_210),
            )
            .emits(&expire, Expired)
        },
        Case {
            prev: 10140,
            flips: true,
            check: |t, _| t.state.role_uncertain && t.state.role_history.is_empty(),
            ..case(
                "L21 IDLE: close BEYOND on the far side",
                LsmRow::L21,
                Idle,
                Input::Close(Ohlc(10140, 10160, 10130, 10150)),
            )
            .emits(&[(LsmRow::L21, K::RoleUncertain)], Idle)
        },
    ]
}

fn testing_cases() -> Vec<Case> {
    use LsmPhase::*;
    let held = [(LsmRow::L06, K::LevelHeld)];
    vec![
        Case {
            check: |t, _| {
                t.state.accept_count == 1
                    && t.state.dwell == 0
                    && t.state.break_id.is_some_and(|b| b.0 == 1)
            },
            ..case(
                "L05 TESTING: BEYOND close, no ACCEPT on the break bar (T33)",
                LsmRow::L05,
                Testing,
                Input::Close(BEYOND_CLOSE),
            )
            .emits(&[(LsmRow::L05, K::CloseBreak)], BrokenProv)
        },
        Case {
            check: |_, e| held_shape_of(e) == Some(HeldShape::Reject),
            ..case(
                "L06 TESTING: REJECT (T108 RF fire)",
                LsmRow::L06,
                Testing,
                Input::Close(REJECT_CLOSE),
            )
            .emits(&held, Held)
        },
        Case {
            check: |_, e| held_shape_of(e) == Some(HeldShape::Sweep),
            ..case(
                "L06 TESTING: SWEEP",
                LsmRow::L06,
                Testing,
                Input::Close(Ohlc(10050, 10110, 9950, 9960)),
            )
            .emits(&held, Held)
        },
        Case {
            check: |_, e| held_shape_of(e) == Some(HeldShape::Depart),
            ..case(
                "L06 TESTING: DEPART at 1.0·A (T58)",
                LsmRow::L06,
                Testing,
                Input::Close(Ohlc(9950, 9960, 9890, 9900)),
            )
            .emits(&held, Held)
        },
        Case {
            check: |t, _| t.state.dwell == 1,
            ..case(
                "L07 TESTING: NEAR_OUT without shape",
                LsmRow::L07,
                Testing,
                Input::Close(Ohlc(9960, 9990, 9950, 9980)),
            )
        },
        Case {
            check: |t, _| t.state.dwell == 1,
            ..case(
                "L08 TESTING: FAR_HALF",
                LsmRow::L08,
                Testing,
                Input::Close(FAR_HALF_CLOSE),
            )
        },
        Case {
            setup: |t| t.state.dwell = 11,
            check: |t, _| t.state.geom.is_none() && t.state.dwell == 0,
            ..case(
                "L09 TESTING: dwell reaches 12",
                LsmRow::L09,
                Testing,
                Input::Close(FAR_HALF_CLOSE),
            )
            .emits(&[(LsmRow::L09, K::TestTimeout)], Approaching)
        },
        Case {
            view_present: false,
            check: |t, _| t.state.pending_expire && t.state.dwell == 1,
            ..case(
                "L19 TESTING: view gone, no result yet",
                LsmRow::L19,
                Testing,
                Input::Close(FAR_HALF_CLOSE),
            )
        },
        Case {
            view_present: false,
            setup: |t| t.state.pending_expire = true,
            check: |t, _| t.progress.expire_next_close,
            ..case(
                "L19 TESTING: pending zone publishes its HELD alone, expires on the next close",
                LsmRow::L19,
                Testing,
                Input::Close(REJECT_CLOSE),
            )
            .emits(&[(LsmRow::L06, K::LevelHeld)], Held)
        },
        Case {
            view_present: false,
            setup: |t| {
                t.state.pending_expire = true;
                t.progress.expire_next_close = true;
            },
            check: |t, _| !t.progress.expire_next_close,
            ..case(
                "L19 HELD: the deferred expiry completes on the next close",
                LsmRow::L18,
                Held,
                Input::Close(REJECT_CLOSE),
            )
            .emits(&[(LsmRow::L18, K::LevelExpire)], Expired)
        },
        Case {
            view_present: false,
            setup: |t| {
                t.state.pending_expire = true;
                t.state.dwell = 11;
            },
            ..case(
                "L19 TESTING: a TEST_TIMEOUT result still expires on its own close",
                LsmRow::L09,
                Testing,
                Input::Close(FAR_HALF_CLOSE),
            )
            .emits(
                &[(LsmRow::L09, K::TestTimeout), (LsmRow::L18, K::LevelExpire)],
                Expired,
            )
        },
        Case {
            setup: |t| t.state.dwell = 3,
            check: |t, _| t.state.dwell == 3,
            ..case(
                "L20 TESTING: GAPPED sTF bar (T94)",
                LsmRow::L20,
                Testing,
                Input::Gapped,
            )
            .emits(&[(LsmRow::L20, K::CapabilityGap)], Testing)
        },
    ]
}

fn flipped_role(t: &LevelTrack) -> bool {
    let expected = match t.state.a {
        Above => (StructuralRole::Resistance, StructuralRole::Support),
        Below => (StructuralRole::Support, StructuralRole::Resistance),
    };
    let history = &t.state.role_history;
    history.len() == 1
        && (history[0].from, history[0].to) == expected
        && history[0].at == hour(2)
        && t.state.geom.is_none()
        && t.state.accept_count == 0
}

fn broken_cases() -> Vec<Case> {
    use LsmPhase::*;
    let accept = |row| [(row, K::Accept), (row, K::RoleFlip)];
    let pending = [(LsmRow::L12, K::RetestPending)];
    let frozen = |t: &LevelTrack, _: &[LevelEvent]| t.state.accept_count == 1 && t.state.dwell == 1;
    vec![
        Case {
            flips: true,
            check: |t, _| flipped_role(t),
            ..case(
                "L10 BROKEN_PROV: second BEYOND close",
                LsmRow::L10,
                BrokenProv,
                Input::Close(Ohlc(10130, 10160, 10120, 10150)),
            )
            .emits(&accept(LsmRow::L10), Idle)
        },
        Case {
            setup: |t| t.state.departure_ok = true,
            flips: true,
            check: |t, e| flipped_role(t) && e.iter().any(|e| e.kind == K::Accept && e.retest_hold),
            ..case(
                "L11 BROKEN_PROV: RETEST_HOLD",
                LsmRow::L11,
                BrokenProv,
                Input::Close(Ohlc(10110, 10122, 10105, 10120)),
            )
            .emits(&accept(LsmRow::L11), Idle)
        },
        Case {
            check: frozen,
            ..case(
                "L12 BROKEN_PROV: DEAD close, count frozen (T54)",
                LsmRow::L12,
                BrokenProv,
                Input::Close(DEAD_CLOSE),
            )
            .emits(&pending, BrokenProv)
        },
        Case {
            check: frozen,
            ..case(
                "L12 BROKEN_PROV: FAR_HALF close, count frozen (T54)",
                LsmRow::L12,
                BrokenProv,
                Input::Close(FAR_HALF_CLOSE),
            )
            .emits(&pending, BrokenProv)
        },
        Case {
            setup: |t| t.state.dwell = 2,
            check: |t, _| {
                t.state.accept_count == 0
                    && t.state.dwell == 0
                    && t.state.episode_id.0 == 1
                    && t.state.geom.is_some()
            },
            ..case(
                "L13 BROKEN_PROV: dwell 3 counting DEAD (T55)",
                LsmRow::L13,
                BrokenProv,
                Input::Close(DEAD_CLOSE),
            )
            .emits(&[(LsmRow::L13, K::BreakVoid)], Testing)
        },
        Case {
            check: |t, e| {
                t.state.episode_id.0 == 2
                    && t.state.fail_count == 1
                    && e.iter().all(|e| e.episode_id.0 == 2)
            },
            ..case(
                "L14 BROKEN_PROV: close <= mid (T54)",
                LsmRow::L14,
                BrokenProv,
                Input::Close(Ohlc(10060, 10070, 10030, 10040)),
            )
            .emits(&[(LsmRow::L14, K::BreakFail)], Testing)
        },
    ]
}

fn held_cases() -> Vec<Case> {
    use LsmPhase::*;
    vec![
        Case {
            check: |t, e| {
                t.state.episode_id.0 == 2
                    && t.state.accept_count == 1
                    && e.iter().all(|e| e.episode_id.0 == 2)
            },
            ..case(
                "L15 HELD: BEYOND close = new episode, same-bar TOUCH + CLOSE_BREAK (T107)",
                LsmRow::L15,
                Held,
                Input::Close(Ohlc(10050, 10150, 10040, 10140)),
            )
            .emits(
                &[(LsmRow::L15, K::Touch), (LsmRow::L15, K::CloseBreak)],
                BrokenProv,
            )
        },
        Case {
            check: |t, _| t.state.geom.is_none(),
            ..case(
                "L17 HELD: close 210 out",
                LsmRow::L17,
                Held,
                Input::Close(LEAVE_210),
            )
            .emits(&[(LsmRow::L17, K::LevelLeave)], Idle)
        },
    ]
}

fn run_case(case: &Case, a: ApproachSide) -> Fallible<(LevelTrack, Vec<LevelEvent>)> {
    let prev = match a {
        Below => case.prev,
        Above => mirror(case.prev),
    };
    let mut start = track(case.phase, a, prev)?;
    (case.setup)(&mut start);
    let entry = zone_entry(RelativePosition::Inside)?;
    let view = case.view_present.then_some(&entry);
    let policy = policy();
    Ok(match case.input {
        Input::Minute(ohlc) => {
            let bar = m1(1, 10, ohlc.oriented(a))?;
            lsm_on_1m(&start, view, &bar, &ctx(bar.close_time()?), &policy)?
        }
        Input::Close(ohlc) => {
            let bar = h1(1, ohlc.oriented(a))?;
            let close = StfClose::Closed {
                bar: &bar,
                range_source: RangeSource::Intrabar,
            };
            lsm_on_stf_close(&start, view, close, &ctx(bar.close_time()?), &policy)?
        }
        Input::Gapped => {
            let bar_ref = h1(1, Ohlc(LO, LO, LO, LO))?.bar_ref()?;
            let close = StfClose::Gapped { bar_ref };
            lsm_on_stf_close(&start, view, close, &ctx(bar_ref.close_time), &policy)?
        }
    })
}

#[test]
fn every_row_is_reached_for_both_approach_sides() -> TestResult {
    let cases = [
        range_cases(),
        live_cases(),
        testing_cases(),
        broken_cases(),
        held_cases(),
    ];
    let mut reached = BTreeSet::new();
    for case in cases.iter().flatten() {
        for a in [Below, Above] {
            let label = format!("{} (a = {a:?})", case.name);
            let (after, events) = run_case(case, a)?;
            assert_eq!(rows_kinds(&events), case.events, "{label}: events");
            assert_eq!(after.state.phase, case.after, "{label}: phase");
            let a_after = if case.flips { flip(a) } else { a };
            assert_eq!(after.state.a, a_after, "{label}: a");
            assert!(
                (case.check)(&after, &events),
                "{label}: {after:?} {events:?}"
            );
        }
        reached.insert(case.row);
    }
    assert_eq!(reached.len(), 21, "rows reached: {reached:?}");
    Ok(())
}

/// n_arm 1.5 arms, one LEVEL_APPROACH however often the price stays near (T30), n_leave 2.0
/// leaves on a close only, and a TESTING departure is caught by DEPART at 1.0·A first.
#[test]
fn approach_hysteresis_single_approach_and_depart_first_t30() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9700)?;
    assert!(
        run.minute(1, Ohlc(9700, 9845, 9700, 9840))?.is_empty(),
        "160 from the band: not armed"
    );
    let approach = run.minute(2, Ohlc(9840, 9855, 9835, 9850))?;
    assert_eq!(rows_kinds(&approach), [(LsmRow::L01, K::LevelApproach)]);
    assert_eq!((approach[0].bar_ref.tf, run.state(1)?.a), (Tf::M1, Below));
    assert!(
        run.minute(3, Ohlc(9850, 9875, 9845, 9870))?.is_empty(),
        "no second APPROACH (T30)"
    );
    assert!(
        run.close(Ohlc(9870, 9875, 9805, 9810))?.is_empty(),
        "close 190 out stays APPROACHING"
    );
    let leave = run.close(Ohlc(9810, 9815, 9795, 9799))?;
    assert_eq!(
        rows_kinds(&leave),
        [(LsmRow::L04, K::LevelLeave)],
        "close 201 out leaves"
    );
    let touch = run.minute(5, Ohlc(9800, 10005, 9800, 9990))?;
    assert_eq!(
        rows_kinds(&touch),
        [(LsmRow::L02, K::LevelApproach), (LsmRow::L02, K::Touch)]
    );
    let depart = run.close(Ohlc(9990, 9995, 9895, 9900))?;
    assert_eq!(rows_kinds(&depart), [(LsmRow::L06, K::LevelHeld)]);
    assert_eq!(depart[0].held_shape, Some(HeldShape::Depart));
    Ok(())
}

/// ACCEPT → ROLE_FLIP keeps the history; the next TOUCH is a new episode with the flipped `a`.
#[test]
fn role_flip_keeps_history_and_retest_is_a_new_episode_t34() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    let touch = run.minute(1, Ohlc(9950, 10010, 9940, 10000))?;
    run.close(Ohlc(10000, 10140, 9990, 10130))?;
    let accept = run.close(Ohlc(10130, 10200, 10125, 10190))?;
    assert_eq!(
        rows_kinds(&accept),
        [(LsmRow::L10, K::Accept), (LsmRow::L10, K::RoleFlip)]
    );
    // ACCEPT and ROLE_FLIP carry the touch they resolve (card join by touch_id).
    assert!(accept.iter().all(|e| e.touch_id == touch[1].touch_id));
    let flipped = run.state(1)?;
    assert_eq!(
        (flipped.phase, flipped.a, flipped.role_history.len()),
        (LsmPhase::Idle, Above, 1)
    );
    let approach = run.minute(1, Ohlc(10190, 10195, 10150, 10160))?;
    assert_eq!(rows_kinds(&approach), [(LsmRow::L01, K::LevelApproach)]);
    let retest = run.minute(2, Ohlc(10160, 10165, 10095, 10110))?;
    assert_eq!(rows_kinds(&retest), [(LsmRow::L02, K::Touch)]);
    let state = run.state(1)?;
    assert_eq!((retest[0].episode_id.0, state.a), (2, Above));
    assert_eq!(
        state.role_history, flipped.role_history,
        "role history preserved"
    );
    Ok(())
}

/// a = ABOVE: one BEYOND close then a close ≥ mid = BREAK_FAIL, new episode (T50); a new BEYOND
/// close gets a new break_id and the next one accepts (T53).
#[test]
fn break_fail_then_new_break_accepts_t50_t53() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Above)?], 10300)?;
    run.minute(1, Ohlc(10300, 10300, 10090, 10095))?;
    assert_eq!(
        rows_kinds(&run.close(Ohlc(10095, 10100, 9960, 9970))?),
        [(LsmRow::L05, K::CloseBreak)]
    );
    let first_break = run.state(1)?.break_id;
    let fail = run.close(Ohlc(9970, 10080, 9965, 10060))?;
    assert_eq!(rows_kinds(&fail), [(LsmRow::L14, K::BreakFail)]);
    let state = run.state(1)?;
    assert_eq!(
        (state.phase, state.episode_id.0, state.fail_count),
        (LsmPhase::Testing, 2, 1)
    );
    assert_eq!(
        rows_kinds(&run.close(Ohlc(10060, 10065, 9960, 9965))?),
        [(LsmRow::L05, K::CloseBreak)]
    );
    let second_break = run.state(1)?.break_id;
    assert!(
        second_break > first_break,
        "new break_id: {first_break:?} → {second_break:?}"
    );
    let accept = run.close(Ohlc(9965, 9970, 9900, 9910))?;
    assert_eq!(
        rows_kinds(&accept),
        [(LsmRow::L10, K::Accept), (LsmRow::L10, K::RoleFlip)]
    );
    assert_eq!(run.state(1)?.a, Below);
    Ok(())
}

/// a = ABOVE: HELD, separation (3 1m bars outside), re-touch, then two BEYOND closes = ACCEPT; the
/// re-touch path never takes L15.
#[test]
fn held_retouch_then_two_beyond_closes_accept_t52() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Above)?], 10300)?;
    run.minute(1, Ohlc(10300, 10300, 10090, 10120))?;
    let held = run.close(Ohlc(10120, 10200, 10090, 10190))?;
    assert_eq!(held_shape_of(&held), Some(HeldShape::Reject));
    let mut events = Vec::new();
    for minute in 1..=3 {
        events.extend(run.minute(minute, Ohlc(10190, 10200, 10180, 10190))?);
    }
    events.extend(run.minute(4, Ohlc(10190, 10190, 10080, 10090))?);
    events.extend(run.close(Ohlc(10190, 10200, 9950, 9960))?);
    events.extend(run.close(Ohlc(9960, 9965, 9900, 9910))?);
    let expected = [
        (LsmRow::L16, K::Touch),
        (LsmRow::L05, K::CloseBreak),
        (LsmRow::L10, K::Accept),
        (LsmRow::L10, K::RoleFlip),
    ];
    assert_eq!(rows_kinds(&events), expected);
    assert!(events[0].retest && events[0].episode_id.0 == 2);
    Ok(())
}

/// BROKEN_PROV: DEAD / FAR_HALF closes keep the count and add dwell; the third (DEAD included) is
/// BREAK_VOID → TESTING with count 0 in the same episode.
#[test]
fn broken_prov_dwell_counts_dead_bars_into_break_void_t55() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    run.minute(1, Ohlc(9950, 10010, 9940, 10000))?;
    run.close(BEYOND_CLOSE)?;
    for ohlc in [DEAD_CLOSE, FAR_HALF_CLOSE] {
        assert_eq!(
            rows_kinds(&run.close(ohlc)?),
            [(LsmRow::L12, K::RetestPending)]
        );
        assert_eq!(run.state(1)?.accept_count, 1);
    }
    assert_eq!(
        rows_kinds(&run.close(DEAD_CLOSE)?),
        [(LsmRow::L13, K::BreakVoid)]
    );
    let state = run.state(1)?;
    assert_eq!(
        (state.phase, state.accept_count, state.episode_id.0),
        (LsmPhase::Testing, 0, 1)
    );
    Ok(())
}

/// Twelve TESTING closes without a result → APPROACHING; the next TOUCH is a new episode.
#[test]
fn test_timeout_after_twelve_closes_then_new_episode_t56() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    run.minute(1, Ohlc(9950, 10010, 9940, 10000))?;
    for _ in 1..12 {
        assert!(run.close(FAR_HALF_CLOSE)?.is_empty());
    }
    assert_eq!(
        rows_kinds(&run.close(FAR_HALF_CLOSE)?),
        [(LsmRow::L09, K::TestTimeout)]
    );
    assert_eq!(run.state(1)?.phase, LsmPhase::Approaching);
    let touch = run.minute(1, FAR_HALF_CLOSE)?;
    assert_eq!(rows_kinds(&touch), [(LsmRow::L02, K::Touch)]);
    assert_eq!(touch[0].episode_id.0, 2);
    Ok(())
}

/// One 1H bar through five zones with 1m and 5m missing: every zone transitions on its own and
/// every event carries the sTF bar (no fill inside that bar).
#[test]
fn stf_range_bar_through_five_zones_t61() -> TestResult {
    let bands = [
        (10000, 10100),
        (10150, 10250),
        (10300, 10400),
        (10450, 10550),
        (10600, 10700),
    ];
    let mut views = Vec::new();
    for (level, (lo, hi)) in (1u64..).zip(bands) {
        views.push(entry(level, lo, hi, RelativePosition::Above)?);
    }
    let (mut run, _) = Runner::start(views, 10900)?;
    let events = run.close_with(Ohlc(10900, 10910, 9800, 9810), RangeSource::StfBar)?;
    let per_zone = [
        (LsmRow::L02, K::LevelApproach),
        (LsmRow::L02, K::Touch),
        (LsmRow::L05, K::CloseBreak),
    ];
    assert_eq!(events.len(), per_zone.len() * bands.len());
    for (level, chunk) in (1u64..).zip(events.chunks(per_zone.len())) {
        assert_eq!(rows_kinds(chunk), per_zone, "zone {level}");
        assert!(chunk.iter().all(|e| e.view_id == view_id(level)));
    }
    let stf_bar = h1(1, Ohlc(10900, 10910, 9800, 9810))?.bar_ref()?;
    assert!(
        events.iter().all(|e| e.bar_ref == stf_bar),
        "sTF bar_ref on every event"
    );
    Ok(())
}

/// GAPPED sTF bar: CAPABILITY_GAP once, no dwell; its late FINALIZED revision is applied in order.
#[test]
fn gapped_bar_holds_transitions_then_late_revision_applies_t94() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    run.minute(1, Ohlc(9950, 10010, 9940, 10000))?;
    run.close(FAR_HALF_CLOSE)?;
    assert_eq!(rows_kinds(&run.gap()?), [(LsmRow::L20, K::CapabilityGap)]);
    assert_eq!(run.state(1)?.dwell, 1, "GAPPED bar adds no dwell");
    run.hour = 2;
    assert!(run.gap()?.is_empty(), "the gap is reported once");
    run.hour = 2;
    assert!(run.close(FAR_HALF_CLOSE)?.is_empty());
    assert_eq!(
        run.state(1)?.dwell,
        2,
        "late FINALIZED revision applied (LATE)"
    );
    Ok(())
}

/// GAP_THROUGH across a data hole: CLOSE_BREAK[GAPPED] with count 1, then ACCEPT by count only;
/// the 1m bars wholly beyond the zone do not flip `a` (L03 precedes L21).
#[test]
fn gap_through_breaks_gapped_and_accepts_by_count_t95() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    assert_eq!(rows_kinds(&run.gap()?), [(LsmRow::L20, K::CapabilityGap)]);
    assert!(run.minute(0, Ohlc(10140, 10150, 10135, 10145))?.is_empty());
    let gap_through = run.close(Ohlc(10140, 10160, 10130, 10150))?;
    assert_eq!(
        rows_kinds(&gap_through),
        [(LsmRow::L03, K::Touch), (LsmRow::L03, K::CloseBreak)]
    );
    assert!(gap_through[1].gapped);
    assert_eq!(run.state(1)?.accept_count, 1);
    let accept = run.close(Ohlc(10150, 10170, 10140, 10160))?;
    assert_eq!(
        rows_kinds(&accept),
        [(LsmRow::L10, K::Accept), (LsmRow::L10, K::RoleFlip)]
    );
    Ok(())
}

/// C40-05 · T06: re-applying a 1m bar or an sTF close is a no-op; polling never adds dwell.
#[test]
fn reapplied_bars_are_noops_c40_05() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    let touch = Ohlc(9950, 10010, 9940, 10000);
    assert_eq!(run.minute(1, touch)?.len(), 2);
    assert!(run.minute(1, touch)?.is_empty());
    run.close(FAR_HALF_CLOSE)?;
    run.hour = 1;
    assert!(run.close(FAR_HALF_CLOSE)?.is_empty());
    run.hour = 1;
    assert!(
        run.minute(1, touch)?.is_empty(),
        "a bar of a closed sTF bar"
    );
    assert_eq!(run.state(1)?.dwell, 1);
    Ok(())
}

/// `lsm_pinned_step` (OBS-05 논지 판정용 핀 기하): BREAK_FAIL re-freezes the live track onto the
/// moved view [10060, 10160] but the pinned track keeps [10000, 10100], so the next close 10130 is
/// FAR_HALF live and a CLOSE_BREAK on the pinned band.
#[test]
fn pinned_step_keeps_the_pinned_band_where_the_live_track_refreezes() -> TestResult {
    let live = track(LsmPhase::BrokenProv, Below, 10130)?;
    let pinned_geom = frozen_geom()?;
    let pinned = create_pinned_track(&live, &pinned_geom);
    let moved = entry(1, 10060, 10160, RelativePosition::Inside)?;
    let policy = policy();
    let (fail_bar, next_bar) = (
        h1(1, Ohlc(10060, 10070, 10030, 10040))?,
        h1(2, Ohlc(10100, 10135, 10095, 10130))?,
    );
    let close = |bar| StfClose::Closed {
        bar,
        range_source: RangeSource::Intrabar,
    };
    let at = |bar: &crypto_domain::bar::Bar| bar.close_time().map(ctx);
    let (live, live_fail) = lsm_on_stf_close(
        &live,
        Some(&moved),
        close(&fail_bar),
        &at(&fail_bar)?,
        &policy,
    )?;
    let (pinned, pinned_fail) = lsm_pinned_step(
        &pinned,
        &pinned_geom,
        PinnedBar::Close(close(&fail_bar)),
        &at(&fail_bar)?,
        &policy,
    )?;
    assert_eq!(rows_kinds(&live_fail), rows_kinds(&pinned_fail));
    assert_eq!(
        live.state.geom.map(|g| g.lo),
        Some(px(10060)),
        "live re-froze"
    );
    assert_eq!(
        pinned.state.geom.map(|g| g.lo),
        Some(px(LO)),
        "pinned kept the band"
    );
    let (_, live_next) = lsm_on_stf_close(
        &live,
        Some(&moved),
        close(&next_bar),
        &at(&next_bar)?,
        &policy,
    )?;
    let (_, pinned_next) = lsm_pinned_step(
        &pinned,
        &pinned_geom,
        PinnedBar::Close(close(&next_bar)),
        &at(&next_bar)?,
        &policy,
    )?;
    assert!(live_next.is_empty(), "{live_next:?}");
    assert_eq!(rows_kinds(&pinned_next), [(LsmRow::L05, K::CloseBreak)]);
    Ok(())
}

/// Ablation ⑯ ε (`lsm.eps_uncertainty_c` 1.0): the TOUCH freeze of a 400-wide zone band gets
/// ε = 0.25·A + 1.0 · (400 / 2) = 225 instead of 25 (uncertainty = band half-width, Arm A
/// `Level.uncertainty`).
#[test]
fn eps_includes_the_uncertainty_term_under_arm_16() -> TestResult {
    let wide = entry(1, 9_900, 10_300, RelativePosition::Below)?;
    let idle = track(LsmPhase::Idle, Below, 9_850)?;
    let bar = m1(1, 10, Ohlc(9_890, 9_910, 9_880, 9_905))?;
    let at = ctx(bar.close_time()?);
    let arm = crypto_map::policy::LsmPolicy {
        eps_uncertainty_c: crypto_domain::num::Rate(crypto_domain::num::E8),
        ..policy()
    };
    let eps = |policy| -> Fallible<Option<crypto_domain::num::Px>> {
        let (after, _) = lsm_on_1m(&idle, Some(&wide), &bar, &at, &policy)?;
        Ok(after.state.geom.map(|g| g.eps))
    };
    assert_eq!(eps(policy())?, Some(px(EPS)), "canon ε");
    assert_eq!(eps(arm)?, Some(px(225)), "ε + c·uncertainty");
    Ok(())
}

/// OBS-05 "종가 대역" boundaries on the frozen geometry (ε = 25), a = BELOW and mirrored.
#[test]
fn close_bands_split_at_the_canon_boundaries() -> TestResult {
    use CloseBand::*;
    let geom = frozen_geom()?;
    let rows = [
        (LO - 1, NearOut),
        (LO, NearHalf),
        (MID, NearHalf),
        (MID + 1, FarHalf),
        (HI, FarHalf),
        (HI + 1, Dead),
        (HI + EPS - 1, Dead),
        (HI + EPS, Beyond),
    ];
    for (close, band) in rows {
        assert_eq!(
            evaluate_close_band(px(close), &geom, Below),
            band,
            "BELOW {close}"
        );
        let mirrored = mirror(close);
        assert_eq!(
            evaluate_close_band(px(mirrored), &geom, Above),
            band,
            "ABOVE {mirrored}"
        );
    }
    Ok(())
}

/// Identity drift (lead decision 2026-09-26, FX BTC H1 view 3094212102): the episode frozen on band
/// A finishes on A; the view id now names the disjoint band B, so the ACCEPT's reversed `a` is not
/// carried: LEVEL_EXPIRE, fresh IDLE on B, and a touch of B from below is an a = BELOW episode.
#[test]
fn view_id_repointed_to_a_disjoint_band_rebinds_after_the_episode() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    run.minute(1, Ohlc(9950, 10010, 9940, 10000))?;
    run.close(BEYOND_CLOSE)?;
    run.views = vec![entry(1, 10400, 10500, RelativePosition::Below)?];
    let accept = run.close(Ohlc(10130, 10160, 10125, 10150))?;
    let expected = [(LsmRow::L10, K::Accept), (LsmRow::L10, K::RoleFlip)];
    assert_eq!(rows_kinds(&accept), expected);
    // The ACCEPT acts on its own close (G-1); the re-bind and its LEVEL_EXPIRE follow on the next.
    let rebind = run.close(Ohlc(10150, 10160, 10140, 10150))?;
    assert_eq!(rows_kinds(&rebind), [(LsmRow::L18, K::LevelExpire)]);
    let fresh = run.state(1)?;
    assert_eq!(
        (fresh.phase, fresh.a, fresh.episode_id.0),
        (LsmPhase::Idle, Below, 1)
    );
    assert!(
        fresh.role_history.is_empty(),
        "role history of band A not carried"
    );
    let touch = run.minute(12, Ohlc(10150, 10410, 10150, 10405))?;
    assert_eq!(
        rows_kinds(&touch),
        [(LsmRow::L02, K::LevelApproach), (LsmRow::L02, K::Touch)]
    );
    let state = run.state(1)?;
    assert_eq!((state.a, touch[1].episode_id.0), (Below, 2));
    assert_eq!(state.geom.map(|g| g.lo), Some(px(10400)));
    Ok(())
}

/// Re-freeze guard (lead decision 2026-09-26): BREAK_FAIL on band A while the view id names the
/// disjoint band B does not re-freeze onto B; the zone counts as vanished (L19), the episode ends
/// with LEVEL_EXPIRE and a fresh IDLE track binds to B in the same close.
#[test]
fn break_fail_with_a_disjoint_view_does_not_refreeze_onto_it() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    run.minute(1, Ohlc(9950, 10010, 9940, 10000))?;
    run.close(BEYOND_CLOSE)?;
    run.views = vec![entry(1, 10400, 10500, RelativePosition::Below)?];
    let fail = run.close(Ohlc(10060, 10070, 10030, 10040))?;
    assert_eq!(rows_kinds(&fail), [(LsmRow::L14, K::BreakFail)]);
    assert!(
        fail.iter().all(|e| e.episode_id.0 == 1),
        "no episode re-frozen on B"
    );
    // The BREAK_FAIL acts on its own close (G-1); the expiry and the re-bind follow on the next.
    let expire = run.close(Ohlc(10040, 10050, 10030, 10040))?;
    assert_eq!(rows_kinds(&expire), [(LsmRow::L18, K::LevelExpire)]);
    let fresh = run.state(1)?;
    assert_eq!(
        (fresh.phase, fresh.a, fresh.geom.is_none()),
        (LsmPhase::Idle, Below, true)
    );
    assert!(!fresh.pending_expire && fresh.fail_count == 0);
    let touch = run.minute(5, Ohlc(10040, 10410, 10040, 10405))?;
    assert_eq!(
        rows_kinds(&touch),
        [(LsmRow::L02, K::LevelApproach), (LsmRow::L02, K::Touch)]
    );
    assert_eq!(run.state(1)?.geom.map(|g| g.lo), Some(px(10400)));
    Ok(())
}

/// Overlapping drift keeps the live state and re-binds, so a chain of overlapping moves keeps it
/// even past the first band; a jump to a disjoint band expires it and starts a fresh IDLE track.
#[test]
fn overlapping_drift_keeps_the_state_disjoint_drift_restarts_it() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9700)?;
    run.minute(1, Ohlc(9700, 9905, 9700, 9900))?;
    for (lo, hi, close) in [(10050, 10150, 9900), (10120, 10220, 9950)] {
        run.views = vec![entry(1, lo, hi, RelativePosition::Below)?];
        assert!(
            run.close(Ohlc(close, close, close, close))?.is_empty(),
            "band {lo}-{hi}"
        );
        assert_eq!(run.state(1)?.phase, LsmPhase::Approaching);
    }
    run.views = vec![entry(1, 10400, 10500, RelativePosition::Below)?];
    let drift = run.close(Ohlc(9950, 9950, 9950, 9950))?;
    assert_eq!(rows_kinds(&drift), [(LsmRow::L18, K::LevelExpire)]);
    assert_eq!(run.state(1)?.phase, LsmPhase::Idle);
    Ok(())
}

fn scripted_run() -> Fallible<(String, Vec<LevelEvent>)> {
    let views = vec![
        zone_entry(RelativePosition::Below)?,
        entry(2, 10400, 10500, RelativePosition::Below)?,
    ];
    let (mut run, mut events) = Runner::start(views, 9900)?;
    events.extend(run.minute(1, Ohlc(9950, 10010, 9940, 10000))?);
    events.extend(run.close(BEYOND_CLOSE)?);
    events.extend(run.close(DEAD_CLOSE)?);
    events.extend(run.gap()?);
    events.extend(run.close(Ohlc(10110, 10300, 10100, 10290))?);
    events.extend(run.minute(1, Ohlc(10290, 10420, 10280, 10410))?);
    events.extend(run.close(Ohlc(10410, 10420, 10150, 10160))?);
    Ok((format!("{:?}", run.book), events))
}

/// Same inputs in the same order → identical events and book; every idempotency key is unique.
#[test]
fn same_inputs_give_identical_events_with_unique_keys() -> TestResult {
    let (book, events) = scripted_run()?;
    assert_eq!(scripted_run()?, (book, events.clone()));
    assert!(events.len() >= 8, "{events:?}");
    let keys: BTreeSet<_> = events.iter().map(LevelEvent::idempotency_key).collect();
    assert_eq!(keys.len(), events.len());
    Ok(())
}

/// A new view with price inside takes `a` from the NEAR_HALF split.
#[test]
fn inside_view_takes_its_side_from_mid() -> TestResult {
    for (close, side) in [(10050, Below), (10051, Above)] {
        let (run, _) = Runner::start(vec![zone_entry(RelativePosition::Inside)?], close)?;
        assert_eq!(run.state(1)?.a, side, "close {close}");
    }
    Ok(())
}

/// Silent expiry (lead decision 2026-09-26): an IDLE track that never emitted leaves the book on
/// L18 without LEVEL_EXPIRE.
#[test]
fn never_active_idle_track_disappears_silently() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9700)?;
    run.views.clear();
    assert!(run.close(Ohlc(9700, 9710, 9690, 9700))?.is_empty());
    assert!(run.book.tracks.is_empty());
    Ok(())
}

/// The close returns the final state of every track it expired: a vanished APPROACHING track
/// (L18, dropped from the book) and the predecessor an identity-drift re-bind replaced.
#[test]
fn close_returns_the_final_states_of_expired_tracks() -> TestResult {
    let views = vec![
        zone_entry(RelativePosition::Below)?,
        entry(2, 10400, 10500, RelativePosition::Below)?,
    ];
    let (mut run, _) = Runner::start(views, 9700)?;
    let approach = run.minute(1, Ohlc(9700, 9865, 9700, 9860))?;
    run.views = vec![entry(2, 11000, 11100, RelativePosition::Below)?];
    let step = run.close_step(Ohlc(9860, 9865, 9850, 9860), RangeSource::Intrabar)?;
    assert_eq!(rows_kinds(&step.events), [(LsmRow::L18, K::LevelExpire)]);
    let expired: Vec<_> = step
        .expired
        .iter()
        .map(|t| (t.state.view_id, t.state.phase))
        .collect();
    assert_eq!(
        expired,
        [
            (view_id(1), LsmPhase::Expired),
            (view_id(2), LsmPhase::Expired)
        ]
    );
    assert_eq!(
        step.expired[0].state.track_id, approach[0].track_id,
        "the L18 track"
    );
    let fresh = run.state(2)?;
    assert_ne!(
        fresh.track_id, step.expired[1].state.track_id,
        "drift predecessor replaced"
    );
    assert!(run.book.read_track(view_id(1)).is_none());
    Ok(())
}

/// Track continuity (lead decision 2026-09-26): the view id changes (anchor member replaced) while
/// the band overlaps; the APPROACHING track is re-keyed without LEVEL_EXPIRE and its next event
/// carries the same `track_id` with the new `view_id`.
#[test]
fn anchor_change_rekeys_an_approaching_track_without_expiry() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9700)?;
    let approach = run.minute(1, Ohlc(9700, 9865, 9700, 9860))?;
    assert_eq!(rows_kinds(&approach), [(LsmRow::L01, K::LevelApproach)]);
    run.views = vec![entry(2, 10010, 10110, RelativePosition::Below)?];
    assert!(
        run.close(Ohlc(9860, 9875, 9855, 9870))?.is_empty(),
        "no LEVEL_EXPIRE"
    );
    assert!(run.book.read_track(view_id(1)).is_none());
    let rekeyed = run.state(2)?;
    assert_eq!(
        (rekeyed.phase, rekeyed.track_id),
        (LsmPhase::Approaching, approach[0].track_id)
    );
    let touch = run.minute(3, Ohlc(9870, 10020, 9865, 10015))?;
    assert_eq!(rows_kinds(&touch), [(LsmRow::L02, K::Touch)]);
    assert_eq!(
        (touch[0].track_id, touch[0].view_id),
        (approach[0].track_id, view_id(2))
    );
    Ok(())
}

/// `touch_id` (OBS-05 L02, T60): set on TOUCH, carried through the break and the BREAK_FAIL episode
/// that follows; the LEAVE that ends the chain carries the touch it resolves (lead decision
/// 2026-09-26) and the track holds none afterwards, so the next APPROACH has no touch.
#[test]
fn touch_id_follows_the_episode_chain_and_resolves_on_leave() -> TestResult {
    let (mut run, _) = Runner::start(vec![zone_entry(RelativePosition::Below)?], 9900)?;
    let touch = run.minute(1, Ohlc(9950, 10010, 9940, 10000))?;
    let touch_id = touch[1].touch_id.ok_or("TOUCH carries touch_id")?;
    let expected = compute_lsm_touch_id(
        touch[1].track_id,
        Tf::H1,
        EpisodeId(1),
        touch[1].bar_ref.close_time,
    )?;
    assert_eq!(touch_id, expected);
    let mut chain = run.close(BEYOND_CLOSE)?;
    chain.extend(run.close(Ohlc(10060, 10070, 10030, 10040))?);
    chain.extend(run.close(Ohlc(9990, 9995, 9895, 9900))?);
    let kinds = [
        (LsmRow::L05, K::CloseBreak),
        (LsmRow::L14, K::BreakFail),
        (LsmRow::L06, K::LevelHeld),
    ];
    assert_eq!(rows_kinds(&chain), kinds);
    assert!(
        chain.iter().all(|e| e.touch_id == Some(touch_id)),
        "{chain:?}"
    );
    assert_eq!(run.state(1)?.episode_id.0, 2);
    let leave = run.close(LEAVE_210)?;
    assert_eq!(rows_kinds(&leave), [(LsmRow::L17, K::LevelLeave)]);
    assert_eq!(
        leave[0].touch_id,
        Some(touch_id),
        "LEAVE carries the touch it resolves"
    );
    assert_eq!(run.state(1)?.touch_id, None);
    let approach = run.minute(1, Ohlc(9790, 9865, 9785, 9860))?;
    assert_eq!(rows_kinds(&approach), [(LsmRow::L01, K::LevelApproach)]);
    assert_eq!(approach[0].touch_id, None, "no touch lineage");
    Ok(())
}

/// A view id that reappears after its track expired starts a new track (new `track_id`); the
/// idempotency keys of both lives stay distinct.
#[test]
fn reappearing_view_id_gets_a_new_track_with_distinct_keys() -> TestResult {
    let entry_1 = zone_entry(RelativePosition::Below)?;
    let (mut run, _) = Runner::start(vec![entry_1.clone()], 9700)?;
    let mut events = run.minute(1, Ohlc(9700, 9865, 9700, 9860))?;
    run.views.clear();
    events.extend(run.close(Ohlc(9860, 9865, 9850, 9860))?);
    run.views = vec![entry_1];
    events.extend(run.close(Ohlc(9860, 9865, 9700, 9700))?);
    events.extend(run.minute(1, Ohlc(9700, 9865, 9700, 9860))?);
    let kinds = [
        (LsmRow::L01, K::LevelApproach),
        (LsmRow::L18, K::LevelExpire),
        (LsmRow::L01, K::LevelApproach),
    ];
    assert_eq!(rows_kinds(&events), kinds);
    assert_ne!(events[0].track_id, events[2].track_id);
    assert_eq!(
        (events[0].view_id, events[0].episode_id),
        (events[2].view_id, events[2].episode_id)
    );
    let keys: BTreeSet<_> = events.iter().map(LevelEvent::idempotency_key).collect();
    assert_eq!(keys.len(), events.len());
    Ok(())
}

/// D-70: an overlay view gets its own track and the same rows as a structure view; when it
/// vanishes its track is never re-keyed (not onto the next overlay, not onto an overlapping
/// structure view): it expires and the new views start fresh IDLE tracks.
#[test]
fn overlay_views_get_tracks_and_a_vanished_overlay_track_never_rekeys() -> TestResult {
    let (mut run, _) = Runner::start(vec![], 9700)?;
    run.overlays = vec![overlay_entry(5, LO, HI, RelativePosition::Below)?];
    assert!(run.close(Ohlc(9700, 9705, 9695, 9700))?.is_empty());
    let approach = run.minute(1, Ohlc(9700, 9865, 9700, 9860))?;
    assert_eq!(rows_kinds(&approach), [(LsmRow::L01, K::LevelApproach)]);
    assert_eq!(approach[0].view_id, overlay_id(5));
    run.overlays = vec![overlay_entry(6, 10010, 10110, RelativePosition::Below)?];
    run.views = vec![entry(2, 10020, 10120, RelativePosition::Below)?];
    let step = run.close_step(Ohlc(9860, 9875, 9855, 9870), RangeSource::Intrabar)?;
    assert_eq!(rows_kinds(&step.events), [(LsmRow::L18, K::LevelExpire)]);
    assert!(run.book.read_track(overlay_id(5)).is_none());
    let overlay = run
        .book
        .read_track(overlay_id(6))
        .ok_or("new overlay track")?;
    let structure = run.book.read_track(view_id(2)).ok_or("structure track")?;
    assert_eq!(overlay.state.phase, LsmPhase::Idle);
    assert_eq!(structure.state.phase, LsmPhase::Idle);
    assert_ne!(overlay.state.track_id, approach[0].track_id);
    assert_ne!(structure.state.track_id, approach[0].track_id);
    Ok(())
}
