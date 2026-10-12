//! Incremental finalized-bar cuts must reproduce cumulative PIT producers without future data.
mod producers_fixture;

use crypto_domain::bar::{Bar, SeriesOrigin};
use crypto_domain::num::{Px, Ts};
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::member::MemberSource;
use crypto_map::policy::MapPolicy;
use crypto_map::producers::{MapBars, MapStream, PitFacts, StreamLimits, build_pit_facts};
use producers_fixture::{
    HOUR, PeriodBars, SwingFixture, TestResult, VP_ROWS, build_bars, day, input, no_bars,
    period_bars, tenths, vp_policy,
};

fn limits() -> StreamLimits {
    StreamLimits {
        max_bars_per_tf: 1024,
        max_zones: 4096,
        max_revisions: 16384,
        max_live_members: 4096,
    }
}

fn closed_by(bars: &[Bar], at: Ts) -> Result<&[Bar], Box<dyn std::error::Error>> {
    let mut count = 0;
    for bar in bars {
        if bar.close_time()? > at {
            break;
        }
        count += 1;
    }
    Ok(&bars[..count])
}

fn truncate<'a>(bars: &MapBars<'a>, at: Ts) -> Result<MapBars<'a>, Box<dyn std::error::Error>> {
    Ok(MapBars {
        mo1: closed_by(bars.mo1, at)?,
        w1: closed_by(bars.w1, at)?,
        d1: closed_by(bars.d1, at)?,
        h4: closed_by(bars.h4, at)?,
        h1: closed_by(bars.h1, at)?,
        m15: &[],
    })
}

/// A few semantic boundaries, rather than a full-history batch rebuild at every input bar.
fn assert_stream_matches_batch(
    bars: MapBars<'_>,
    policy: &MapPolicy,
    cuts: &[Ts],
) -> Result<Vec<PitFacts>, Box<dyn std::error::Error>> {
    let mut stream = MapStream::new(Symbol::BTC, tenths(1), policy, limits())?;
    let mut previous = None;
    let mut held = Vec::new();
    let mut snapshots = Vec::new();
    for at in cuts {
        let prefix = truncate(&bars, *at)?;
        let mut arrivals = Vec::new();
        for series in [prefix.mo1, prefix.w1, prefix.d1, prefix.h4, prefix.h1] {
            for bar in series {
                if previous.is_none_or(|last| bar.close_time().is_ok_and(|close| close > last)) {
                    arrivals.push(bar.clone());
                }
            }
        }
        let streamed = stream.apply_closed(&arrivals, *at)?;
        let batch = build_pit_facts(&input(*at, prefix), policy)?;
        let expected = format!("{batch:?}");
        assert_eq!(format!("{streamed:?}"), expected, "cut {at:?}");
        let counts = stream.measure_book();
        assert_eq!(counts.zones, streamed.zones().len());
        assert_eq!(counts.live_members, streamed.members().len());
        assert_eq!(
            counts.revisions,
            streamed
                .zones()
                .iter()
                .map(|zone| zone.revisions().len())
                .sum::<usize>()
        );
        snapshots.push(expected);
        held.push(streamed);
        previous = Some(*at);
    }
    // Keeping old Arc-backed facts alive cannot let later arrivals rewrite their histories.
    for (facts, snapshot) in held.iter().zip(snapshots) {
        assert_eq!(format!("{facts:?}"), snapshot);
    }
    let last = *cuts.last().ok_or("no cuts")?;
    let prefix = truncate(&bars, last)?;
    assert_eq!(
        stream.retained_bars(),
        [prefix.mo1, prefix.w1, prefix.d1, prefix.h4, prefix.h1]
            .iter()
            .map(|series| series.len())
            .sum::<usize>()
    );
    Ok(held)
}

#[test]
fn seed_then_new_timeframe_closes_match_exact_cumulative_facts() -> TestResult {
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
    let cuts = [29, 30, 36, 37, 38, 40, 42].map(|index| fixture.close(index));
    let facts = assert_stream_matches_batch(bars, &vp_policy(), &cuts)?;
    assert!(facts.iter().any(|facts| {
        facts
            .members()
            .iter()
            .any(|member| member.source == MemberSource::SwingPivot)
    }));
    assert!(
        facts
            .last()
            .ok_or("last facts")?
            .zones()
            .iter()
            .any(|zone| zone.revisions().len() > 1)
    );
    Ok(())
}

#[test]
fn gapped_pivot_arrivals_preserve_unaffected_lineage() -> TestResult {
    let fixture = SwingFixture::load()?;
    let h4: Vec<_> = fixture
        .bars
        .iter()
        .enumerate()
        .filter(|(index, _)| *index != 34)
        .map(|(_, bar)| bar.clone())
        .collect();
    let cuts = [29, 30, 33, 35, 36, 38, 42].map(|index| fixture.close(index));
    let facts = assert_stream_matches_batch(
        MapBars {
            h4: &h4,
            ..no_bars()
        },
        &MapPolicy::v3_initial(),
        &cuts,
    )?;
    let last = facts.last().ok_or("last facts")?;
    assert_eq!(last.members().len(), 1);
    assert_eq!(last.members()[0].anchor, tenths(950));
    Ok(())
}

#[test]
fn empty_cut_retires_previous_day_before_next_observed_bar() -> TestResult {
    let rows = [
        ([1000, 1100, 1000, 1050], 1),
        ([1050, 1120, 1020, 1100], 1),
        ([1100, 1200, 1100, 1180], 1),
        ([1180, 1250, 1150, 1200], 1),
        ([1200, 1260, 1190, 1210], 1),
        ([1210, 1300, 1200, 1290], 1),
    ];
    let full = build_bars(Tf::D1, day(2026, 9, 14)?, &rows)?;
    let d1: Vec<_> = full
        .into_iter()
        .enumerate()
        .filter(|(index, _)| *index != 3)
        .map(|(_, bar)| bar)
        .collect();
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    let cuts = [17, 18, 19, 20]
        .map(|date| day(2026, 9, date))
        .into_iter()
        .collect::<Result<Vec<_>, _>>()?;
    let facts = assert_stream_matches_batch(
        MapBars {
            d1: &d1,
            ..no_bars()
        },
        &policy,
        &cuts,
    )?;
    assert_eq!(facts[0].members().len(), 2);
    assert!(facts[1].members().is_empty());
    assert!(facts[2].members().is_empty());
    assert_eq!(facts[3].members().len(), 2);
    assert_eq!(facts[3].unscaled(), 6);
    Ok(())
}

#[test]
fn empty_missing_hour_cut_retires_naked_poc_without_fabricating_visit() -> TestResult {
    let start = day(2026, 9, 22)?;
    let d1 = build_bars(
        Tf::D1,
        day(2026, 9, 20)?,
        &[
            ([1000, 1050, 950, 1000], 1),
            ([1000, 1040, 980, 1020], 1),
            ([1020, 1040, 1000, 1005], 1),
        ],
    )?;
    let mut rows = vec![([1020, 1040, 1000, 1010], 4)];
    rows.extend([([1005, 1010, 1000, 1005], 10); 23]);
    rows.extend([([1020, 1030, 1020, 1025], 1); 3]);
    let full = build_bars(Tf::H1, start, &rows)?;
    let h1: Vec<_> = full
        .into_iter()
        .enumerate()
        .filter(|(index, _)| *index != 25)
        .map(|(_, bar)| bar)
        .collect();
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    policy.vp_bins = 4;
    let cuts = [24, 25, 26, 27].map(|hours| Ts(start.0 + hours * HOUR));
    let facts = assert_stream_matches_batch(
        MapBars {
            d1: &d1,
            h1: &h1,
            ..no_bars()
        },
        &policy,
        &cuts,
    )?;
    let naked = |facts: &PitFacts| {
        facts
            .members()
            .iter()
            .filter(|member| member.source == MemberSource::NakedPoc)
            .count()
    };
    assert_eq!(
        facts.iter().map(naked).collect::<Vec<_>>(),
        vec![1, 1, 0, 0]
    );
    Ok(())
}

#[test]
fn invalid_new_bar_or_rewind_latches_stream() -> TestResult {
    let bars = build_bars(Tf::H1, day(2026, 9, 21)?, &VP_ROWS)?;
    let policy = vp_policy();
    for case in [
        "symbol",
        "source",
        "provisional",
        "revision",
        "future",
        "repeat",
        "rewind",
        "disorder",
        "tf",
    ] {
        let mut stream = MapStream::new(Symbol::BTC, tenths(1), &policy, limits())?;
        let first_at = bars[0].close_time()?;
        stream.apply_closed(&bars[..1], first_at)?;
        let mut fields = bars[1].clone().into_fields();
        let mut at = bars[2].close_time()?;
        match case {
            "symbol" => fields.series_id.symbol = Symbol::ETH,
            "source" => fields.series_id.origin = SeriesOrigin::Native,
            "provisional" => fields.finalized = false,
            "revision" => {
                fields = bars[0].clone().into_fields();
                fields.bar_source_revision = 1;
            }
            "future" => at = first_at,
            "repeat" => fields = bars[0].clone().into_fields(),
            "rewind" => at = Ts(first_at.0 - 1),
            "tf" => fields.tf = Tf::M15,
            _ => {}
        }
        let invalid = Bar::try_from(fields)?;
        let arrivals = if case == "disorder" {
            vec![bars[2].clone(), invalid]
        } else {
            vec![invalid]
        };
        assert!(
            stream.apply_closed(&arrivals, at).is_err(),
            "accepted {case}"
        );
        assert!(
            stream
                .apply_closed(&bars[3..4], bars[3].close_time()?)
                .is_err(),
            "unlatched {case}"
        );
        assert!(
            stream
                .apply_closed(&[], Ts(bars[3].close_time()?.0 + HOUR))
                .is_err(),
            "empty cut unlatched {case}"
        );
    }
    // Switching venue is also a source change, independent of matching symbol/timeframe.
    let mut stream = MapStream::new(Symbol::BTC, tenths(1), &policy, limits())?;
    stream.apply_closed(&bars[..1], bars[0].close_time()?)?;
    let mut fields = bars[1].clone().into_fields();
    fields.series_id.venue = Venue::Hyperliquid;
    assert!(
        stream
            .apply_closed(&[Bar::try_from(fields)?], bars[1].close_time()?)
            .is_err()
    );
    assert!(stream.apply_closed(&[], bars[2].close_time()?).is_err());
    Ok(())
}

#[test]
fn new_interval_revisions_and_different_origins_per_tf_match_batch() -> TestResult {
    let PeriodBars { d1, .. } = period_bars()?;
    let d1 = d1
        .into_iter()
        .map(|bar| {
            let mut fields = bar.into_fields();
            fields.series_id.origin = SeriesOrigin::Native;
            fields.bar_source_revision = 7;
            Bar::try_from(fields)
        })
        .collect::<Result<Vec<_>, _>>()?;
    let start = day(2026, 9, 21)?;
    let h1 = build_bars(Tf::H1, start, &VP_ROWS)?
        .into_iter()
        .enumerate()
        .map(|(index, bar)| {
            let mut fields = bar.into_fields();
            fields.bar_source_revision = u32::try_from(index + 1)?;
            Ok(Bar::try_from(fields)?)
        })
        .collect::<Result<Vec<_>, Box<dyn std::error::Error>>>()?;
    let cuts = [1, 3, 4].map(|hours| Ts(start.0 + hours * HOUR));
    let facts = assert_stream_matches_batch(
        MapBars {
            d1: &d1,
            h1: &h1,
            ..no_bars()
        },
        &vp_policy(),
        &cuts,
    )?;
    assert!(
        facts
            .last()
            .ok_or("last facts")?
            .members()
            .iter()
            .any(|member| {
                matches!(
                    member.source,
                    MemberSource::VolumePoc | MemberSource::VolumeHvn
                )
            })
    );
    Ok(())
}

#[test]
fn declared_storage_bounds_refuse_and_latch_instead_of_truncating_facts() -> TestResult {
    let PeriodBars { d1, w1, mo1 } = period_bars()?;
    let mut bars = mo1;
    bars.extend(w1);
    bars.extend(d1);
    let at = day(2026, 9, 21)?;
    let policy = vp_policy();
    for bound in ["bars", "zones", "revisions", "members"] {
        let mut limit = limits();
        match bound {
            "bars" => limit.max_bars_per_tf = 1,
            "zones" => limit.max_zones = 1,
            "revisions" => limit.max_revisions = 1,
            _ => limit.max_live_members = 1,
        }
        let mut stream = MapStream::new(Symbol::BTC, tenths(1), &policy, limit)?;
        assert!(
            stream.apply_closed(&bars, at).is_err(),
            "accepted bound {bound}"
        );
        let released = stream.measure_book();
        assert_eq!(released.zones, 0, "retained zones after {bound} refusal");
        assert_eq!(
            released.revisions, 0,
            "retained revisions after {bound} refusal"
        );
        assert_eq!(
            released.live_members, 0,
            "retained members after {bound} refusal"
        );
        assert_eq!(
            stream.retained_bars(),
            0,
            "retained bars after {bound} refusal"
        );
        assert!(
            stream.apply_closed(&[], Ts(at.0 + HOUR)).is_err(),
            "unlatched bound {bound}"
        );
    }
    // A nonempty externally held snapshot owns its historical facts even after the producer
    // releases the refused derived state. The second cut adds a profiled H1 window to live D1.
    let PeriodBars { d1, .. } = period_bars()?;
    let h1 = build_bars(Tf::H1, at, &VP_ROWS)?;
    let mut limit = limits();
    limit.max_live_members = 2;
    let mut stream = MapStream::new(Symbol::BTC, tenths(1), &policy, limit)?;
    let held = stream.apply_closed(&d1, at)?;
    assert_eq!(held.members().len(), 2);
    let before = format!("{held:?}");
    assert!(stream.apply_closed(&h1, h1[3].close_time()?).is_err());
    let released = stream.measure_book();
    assert_eq!(
        (released.zones, released.revisions, released.live_members),
        (0, 0, 0)
    );
    assert_eq!(stream.retained_bars(), 0);
    assert_eq!(format!("{held:?}"), before);
    assert!(stream.apply_closed(&[], Ts(at.0 + 5 * HOUR)).is_err());
    assert_eq!(format!("{held:?}"), before);
    Ok(())
}

#[test]
fn zero_limits_and_nonpositive_ticks_are_refused_at_construction() {
    let policy = vp_policy();
    for bound in ["bars", "zones", "revisions", "members"] {
        let mut limit = limits();
        match bound {
            "bars" => limit.max_bars_per_tf = 0,
            "zones" => limit.max_zones = 0,
            "revisions" => limit.max_revisions = 0,
            _ => limit.max_live_members = 0,
        }
        assert!(MapStream::new(Symbol::BTC, tenths(1), &policy, limit).is_err());
    }
    for tick in [Px(0), Px(-1)] {
        assert!(MapStream::new(Symbol::BTC, tick, &policy, limits()).is_err());
    }
}
