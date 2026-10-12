//! Map replay = batch (STRATEGY §3 OBS-04 "revision 시계열 재생 = 일괄 계산 결과", pre-40% check ②):
//! `MapReplay` loaded once over a range and advanced close by close gives, at every decision time
//! `T`, the facts `build_pit_facts` computes over the same bars truncated to those closed by `T` —
//! zones with their revisions, live members, `unscaled` (full `Debug` form). Fixtures: the producer
//! fixtures (`producers_fixture`) and the GAPPED ones of `producers_gaps.rs` (a missing 4H pivot bar,
//! a missing D1 period, missing 1H hours in a session and after it).
mod producers_fixture;

use std::error::Error;

use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::time::Tf;
use crypto_map::member::MemberSource;
use crypto_map::policy::MapPolicy;
use crypto_map::producers::{MapBars, MapReplay, PitFacts, ProducerError, build_pit_facts};
use producers_fixture::{
    HOUR, PeriodBars, Row, SwingFixture, TestResult, VP_ROWS, build_bars, day, h4_bars, input,
    no_bars, period_bars, vp_policy,
};

/// `bars` without the bars at `holes` (GAPPED intervals).
fn without(bars: &[Bar], holes: &[usize]) -> Vec<Bar> {
    let kept = bars.iter().enumerate().filter(|(i, _)| !holes.contains(i));
    kept.map(|(_, bar)| bar.clone()).collect()
}

/// The bars of `bars` closed by `at`.
fn closed_by(bars: &[Bar], at: Ts) -> Result<&[Bar], Box<dyn Error>> {
    let mut count = 0;
    for bar in bars {
        if bar.close_time()? > at {
            break;
        }
        count += 1;
    }
    Ok(&bars[..count])
}

fn truncate<'b>(bars: &MapBars<'b>, at: Ts) -> Result<MapBars<'b>, Box<dyn Error>> {
    Ok(MapBars {
        mo1: closed_by(bars.mo1, at)?,
        w1: closed_by(bars.w1, at)?,
        d1: closed_by(bars.d1, at)?,
        h4: closed_by(bars.h4, at)?,
        h1: closed_by(bars.h1, at)?,
        m15: &[],
    })
}

/// Every bar close of `bars`, ascending, without repeats.
fn every_close(bars: &MapBars<'_>) -> Result<Vec<Ts>, Box<dyn Error>> {
    let series = [bars.mo1, bars.w1, bars.d1, bars.h4, bars.h1];
    let mut closes = Vec::new();
    for bar in series.iter().flat_map(|tf_bars| tf_bars.iter()) {
        closes.push(bar.close_time()?);
    }
    closes.sort();
    closes.dedup();
    Ok(closes)
}

fn render(facts: &Result<PitFacts, ProducerError>) -> String {
    format!("{facts:?}")
}

/// Replays `bars` to every close (`apply_before` then `apply_through`) and compares each snapshot
/// with the batch run truncated at that close; a second replay holds every snapshot while
/// advancing (copy on write) and they still match at the end. Returns the batch facts for the caller's non-vacuity checks.
fn assert_replay_matches_batch(
    bars: MapBars<'_>,
    policy: &MapPolicy,
) -> Result<Vec<PitFacts>, Box<dyn Error>> {
    let closes = every_close(&bars)?;
    let range_end = *closes.last().ok_or("no close")?;
    let mut batches = Vec::new();
    for close in &closes {
        batches.push(build_pit_facts(
            &input(*close, truncate(&bars, *close)?),
            policy,
        ));
    }
    let range = input(range_end, bars);
    let mut dropping = MapReplay::load(&range, policy)?;
    for (close, batch) in closes.iter().zip(&batches) {
        // The history before the close without a snapshot, then the close itself.
        dropping.apply_before(*close)?;
        let replayed = dropping.apply_through(*close);
        assert_eq!(render(&replayed), render(batch), "T = {close:?}");
    }
    let mut holding = MapReplay::load(&range, policy)?;
    let held: Vec<_> = closes
        .iter()
        .map(|close| holding.apply_through(*close))
        .collect();
    for ((close, replayed), batch) in closes.iter().zip(&held).zip(&batches) {
        assert_eq!(render(replayed), render(batch), "held T = {close:?}");
    }
    Ok(batches.into_iter().collect::<Result<_, _>>()?)
}

fn count_revisions(facts: &PitFacts) -> usize {
    facts
        .zones()
        .iter()
        .map(|lineage| lineage.revisions().len())
        .sum()
}

#[test]
fn replay_equals_batch_at_every_close_on_the_multi_producer_fixture() -> TestResult {
    let fixture = SwingFixture::load()?;
    let h1 = build_bars(Tf::H1, day(2026, 9, 21)?, &VP_ROWS)?;
    let PeriodBars { d1, w1, mo1 } = period_bars()?;
    let bars = MapBars {
        mo1: &mo1,
        w1: &w1,
        d1: &d1,
        h4: &fixture.bars,
        h1: &h1,
        m15: &[],
    };
    let facts = assert_replay_matches_batch(bars, &vp_policy())?;
    // Not vacuous: zones are founded and revised along the range, the swing cluster included.
    let revisions: Vec<usize> = facts.iter().map(count_revisions).collect();
    assert!(revisions.first() < revisions.last(), "{revisions:?}");
    assert!(facts.iter().any(|at| at.members().len() >= 3));
    Ok(())
}

#[test]
fn replay_equals_batch_across_a_gapped_pivot_bar() -> TestResult {
    let fixture = SwingFixture::load()?;
    let bars = without(&fixture.bars, &[34]);
    let facts = assert_replay_matches_batch(h4_bars(&bars), &MapPolicy::v3_initial())?;
    // The lineage revises across the hole (excursions 37..40, held_intact break at 42).
    assert!(facts.last().map(count_revisions) >= Some(6));
    Ok(())
}

/// D1 bars from Monday 2026-09-14; 09-17 (index 3) is GAPPED (`producers_gaps.rs`).
const DAYS: [Row; 6] = [
    ([1000, 1100, 1000, 1050], 1),
    ([1050, 1120, 1020, 1100], 1),
    ([1100, 1200, 1100, 1180], 1),
    ([1180, 1250, 1150, 1200], 1),
    ([1200, 1260, 1190, 1210], 1),
    ([1210, 1300, 1200, 1290], 1),
];

#[test]
fn replay_counts_unscaled_anchors_only_through_each_close() -> TestResult {
    let d1 = without(&build_bars(Tf::D1, day(2026, 9, 14)?, &DAYS)?, &[3]);
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    let bars = MapBars {
        d1: &d1,
        ..no_bars()
    };
    let facts = assert_replay_matches_batch(bars, &policy)?;
    // Warm-up 09-14 · 09-15 and 09-18 after the hole: 2 + 2 + 2 anchors, dated at their closes.
    let unscaled: Vec<u32> = facts.iter().map(PitFacts::unscaled).collect();
    assert_eq!(unscaled, vec![2, 4, 4, 6, 6]);
    Ok(())
}

#[test]
fn replay_equals_batch_around_gapped_session_hours() -> TestResult {
    let session_open = day(2026, 9, 22)?;
    let d1_rows = [
        ([1000, 1050, 950, 1000], 1),
        ([1000, 1040, 980, 1020], 1),
        ([1020, 1040, 1000, 1005], 1),
    ];
    let d1 = build_bars(Tf::D1, day(2026, 9, 20)?, &d1_rows)?;
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    policy.vp_bins = 4;
    let mut rows = vec![([1020, 1040, 1000, 1010], 4)];
    rows.extend(vec![([1005, 1010, 1000, 1005], 10); 23]);
    rows.extend([([1020, 1030, 1020, 1025], 1); 3]);
    let full = build_bars(Tf::H1, session_open, &rows)?;
    // 09-23 01:00 missing: the naked POC published at 09-23 00:00 retires at 02:00 (seen at the
    // next close, 03:00).
    let after_session = without(&full, &[25]);
    let bars = MapBars {
        d1: &d1,
        h1: &after_session,
        ..no_bars()
    };
    let facts = assert_replay_matches_batch(bars, &policy)?;
    let naked_at = |hours: i64| {
        let at = Ts(session_open.0 + hours * HOUR);
        let facts = facts.iter().find(|facts| facts.decision_at() == at);
        let members = facts.map(|facts| facts.members().iter());
        members.map(|members| {
            members
                .filter(|m| m.source == MemberSource::NakedPoc)
                .count()
        })
    };
    assert_eq!((naked_at(24), naked_at(27)), (Some(1), Some(0)));
    // 12:00 missing inside the session: the session abstains at every close.
    let holed = without(&full, &[12]);
    let bars = MapBars {
        d1: &d1,
        h1: &holed,
        ..no_bars()
    };
    assert_replay_matches_batch(bars, &policy)?;
    Ok(())
}

#[test]
fn replay_refuses_a_decision_time_before_the_last_or_after_the_range() -> TestResult {
    let fixture = SwingFixture::load()?;
    let range = input(fixture.close(42), h4_bars(&fixture.bars));
    let policy = MapPolicy::v3_initial();
    let mut replay = MapReplay::load(&range, &policy)?;
    replay.apply_through(fixture.close(36))?;
    let rewind = replay.apply_through(fixture.close(35));
    assert!(matches!(rewind, Err(ProducerError::Replay { .. })));
    let beyond = replay.apply_through(fixture.close(43));
    assert!(matches!(beyond, Err(ProducerError::Replay { .. })));
    Ok(())
}
