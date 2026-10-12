//! Incremental finalized-bar cuts must reproduce cumulative PIT producers without future data.
#[path = "producer_stream_snapshot/m15.rs"]
mod m15;
#[path = "../../crypto-map/tests/producers_fixture/mod.rs"]
mod producers_fixture;
#[path = "producer_stream_snapshot/retention.rs"]
mod retention;

use crypto_domain::bar::Bar;
use crypto_domain::num::Ts;
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_map::member::MemberSource;
use crypto_map::policy::MapPolicy;
use crypto_map::producers::{
    MapBars, MapStream, MapStreamSnapshot, PitFacts, StreamLimits, build_pit_facts,
};
use producers_fixture::{
    HOUR, PeriodBars, SwingFixture, TestResult, VP_ROWS, build_bars, day, input, no_bars,
    period_bars, tenths, vp_policy,
};

struct Artifact<'a>(&'a MapStreamSnapshot);
impl serde::Serialize for Artifact<'_> {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.0.serialize_artifact(serializer)
    }
}
struct LoadedArtifact(MapStreamSnapshot);
impl<'de> serde::Deserialize<'de> for LoadedArtifact {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        MapStreamSnapshot::deserialize_artifact(deserializer).map(Self)
    }
}
struct BoundedStream(SnapshotLimits, bool);
impl<'de> serde::de::DeserializeSeed<'de> for BoundedStream {
    type Value = MapStreamSnapshot;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        if self.1 {
            MapStreamSnapshot::deserialize_snapshot_with_limits(d, self.0)
        } else {
            MapStreamSnapshot::deserialize_artifact_with_limits(d, self.0)
        }
    }
}
fn decode_bounded(
    bytes: &[u8],
    budget: SnapshotLimits,
    native: bool,
) -> Result<MapStreamSnapshot, serde_json::Error> {
    use serde::de::DeserializeSeed;
    let mut d = serde_json::Deserializer::from_slice(bytes);
    let value = BoundedStream(budget, native).deserialize(&mut d)?;
    d.end()?;
    Ok(value)
}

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
        m15: closed_by(bars.m15, at)?,
    })
}

/// A stream that owns a 15m series exactly when the input supplies 15m bars (D-50).
fn create_stream(
    policy: &MapPolicy,
    m15: bool,
) -> Result<MapStream<'_>, crypto_map::producers::ProducerError> {
    if m15 {
        MapStream::create_with_m15(Symbol::BTC, tenths(1), policy, limits())
    } else {
        MapStream::new(Symbol::BTC, tenths(1), policy, limits())
    }
}

/// A few semantic boundaries, rather than a full-history batch rebuild at every input bar.
fn assert_stream_matches_batch(
    bars: MapBars<'_>,
    policy: &MapPolicy,
    cuts: &[Ts],
) -> Result<Vec<PitFacts>, Box<dyn std::error::Error>> {
    let m15 = !bars.m15.is_empty();
    let mut stream = create_stream(policy, m15)?;
    let mut restored = create_stream(policy, m15)?;
    assert_eq!(stream.is_tracking_m15(), m15);
    let mut previous = None;
    let mut held = Vec::new();
    let mut snapshots = Vec::new();
    for at in cuts {
        let prefix = truncate(&bars, *at)?;
        let mut arrivals = Vec::new();
        for series in [
            prefix.mo1, prefix.w1, prefix.d1, prefix.h4, prefix.h1, prefix.m15,
        ] {
            for bar in series {
                if previous.is_none_or(|last| bar.close_time().is_ok_and(|close| close > last)) {
                    arrivals.push(bar.clone());
                }
            }
        }
        let streamed = stream.apply_closed(&arrivals, *at)?;
        let resumed = restored.apply_closed(&arrivals, *at)?;
        assert_eq!(
            format!("{resumed:?}"),
            format!("{streamed:?}"),
            "restored full PIT facts at {at:?}"
        );
        let uninterrupted_wire = serde_json::to_vec(&stream.capture_snapshot_checked(*at)?)?;
        let resumed_wire = serde_json::to_vec(&restored.capture_snapshot_checked(*at)?)?;
        assert_eq!(
            resumed_wire, uninterrupted_wire,
            "restored exact owner at {at:?}"
        );
        let legacy: MapStreamSnapshot = serde_json::from_slice(&resumed_wire)?;
        let compact = serde_json::to_vec(&Artifact(&legacy))?;
        let caller = SnapshotLimits {
            max_entries: 100_000,
            max_string_bytes: 1_000_000,
        };
        for (bytes, native) in [(&resumed_wire, true), (&compact, false)] {
            let bounded = decode_bounded(bytes, caller, native)?;
            assert_eq!(serde_json::to_vec(&bounded)?, resumed_wire);
            // All bars alone fit this budget; bars plus corresponding ATR state do not.
            // The reader must share the stream's original aggregate, not reset each series.
            if stream.retained_bars() > 0 {
                let error = decode_bounded(
                    bytes,
                    SnapshotLimits {
                        max_entries: stream.retained_bars(),
                        ..caller
                    },
                    native,
                )
                .err()
                .ok_or("aggregate native stream budget must refuse")?;
                assert!(
                    error
                        .to_string()
                        .contains("native history decode entry bound"),
                    "{error}"
                );
            }
        }
        let decoded: LoadedArtifact = serde_json::from_slice(&compact)?;
        assert_eq!(
            serde_json::to_vec(&decoded.0)?,
            resumed_wire,
            "compact owned bar/ATR/lineage must retain canonical native state"
        );
        restored = MapStream::restore_snapshot_checked(
            decoded.0,
            Symbol::BTC,
            tenths(1),
            policy,
            limits(),
            *at,
            SnapshotLimits {
                max_entries: 100_000,
                max_string_bytes: 1_000_000,
            },
        )?;
        assert_eq!(
            format!(
                "{:?}",
                restored
                    .read_restored_facts()?
                    .ok_or("missing restored cut")?
            ),
            format!("{streamed:?}"),
            "immediate restored PIT facts at {at:?}"
        );
        assert_eq!(
            serde_json::to_vec(&restored.capture_snapshot_checked(*at)?)?,
            uninterrupted_wire,
            "restore changes owner at {at:?}"
        );
        assert_eq!(
            restored.is_tracking_m15(),
            m15,
            "15m section survives restore"
        );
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
        [
            prefix.mo1, prefix.w1, prefix.d1, prefix.h4, prefix.h1, prefix.m15,
        ]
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
fn source_identity_per_timeframe_survives_json_continuation() -> TestResult {
    let PeriodBars { d1, .. } = period_bars()?;
    let d1 = d1
        .into_iter()
        .map(|bar| {
            let mut fields = bar.into_fields();
            fields.series_id.origin = crypto_domain::bar::SeriesOrigin::Native;
            fields.bar_source_revision = 7;
            Bar::try_from(fields)
        })
        .collect::<Result<Vec<_>, _>>()?;
    let start = day(2026, 9, 21)?;
    let h1 = build_bars(Tf::H1, start, &VP_ROWS)?;
    assert_stream_matches_batch(
        MapBars {
            d1: &d1,
            h1: &h1,
            ..no_bars()
        },
        &vp_policy(),
        &[1, 3, 4].map(|hours| Ts(start.0 + hours * HOUR)),
    )?;
    Ok(())
}

#[test]
fn native_period_projection_can_cross_zero_after_price_collapse() -> TestResult {
    let start = day(2026, 9, 14)?;
    let d1 = build_bars(
        Tf::D1,
        start,
        &[
            ([10000, 11000, 9000, 10000], 1),
            ([10000, 11000, 9000, 10000], 1),
            ([10, 12, 8, 10], 1),
            ([10, 13, 9, 12], 1),
        ],
    )?;
    let mut policy = MapPolicy::v3_initial();
    policy.atr_period = 2;
    let facts = assert_stream_matches_batch(
        MapBars {
            d1: &d1,
            ..no_bars()
        },
        &policy,
        &[d1[2].close_time()?, d1[3].close_time()?],
    )?;
    assert!(
        facts[0]
            .zones()
            .iter()
            .any(|zone| zone
                .revisions()
                .iter()
                .any(|revision| revision.zone.lo.0 < 0)),
        "positive source prices may produce a signed native HIGH projection"
    );
    Ok(())
}

#[test]
fn refused_native_stream_cannot_capture_released_state() -> TestResult {
    let bars = build_bars(Tf::H1, day(2026, 9, 21)?, &VP_ROWS)?;
    let policy = vp_policy();
    let at = bars[0].close_time()?;
    let mut stream = MapStream::new(Symbol::BTC, tenths(1), &policy, limits())?;
    stream.apply_closed(&bars[..1], at)?;
    assert!(stream.apply_closed(&bars[..1], at).is_err());
    assert!(stream.retain_current_revisions().is_err());
    assert!(stream.capture_snapshot_checked(at).is_err());
    assert!(stream.apply_closed(&[], Ts(at.0 + HOUR)).is_err());
    let mut bounded = limits();
    bounded.max_bars_per_tf = 1;
    let mut stream = MapStream::new(Symbol::BTC, tenths(1), &policy, bounded)?;
    assert!(
        stream
            .apply_closed(&bars[..2], bars[1].close_time()?)
            .is_err()
    );
    assert!(
        stream
            .capture_snapshot_checked(bars[1].close_time()?)
            .is_err()
    );
    Ok(())
}

#[test]
fn checkpoint_refuses_different_scope_policy_cut_and_allocation_bound() -> TestResult {
    let fixture = SwingFixture::load()?;
    let policy = vp_policy();
    let at = fixture.close(38);
    let prefix = closed_by(&fixture.bars, at)?;
    let mut stream = MapStream::new(Symbol::BTC, tenths(1), &policy, limits())?;
    stream.apply_closed(prefix, at)?;
    let saved = serde_json::to_vec(&stream.capture_snapshot_checked(at)?)?;
    let budget = SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 1_000_000,
    };
    for case in ["symbol", "tick", "policy", "cut", "bounds"] {
        let mut changed_policy = policy;
        let mut symbol = Symbol::BTC;
        let mut tick = tenths(1);
        let mut cut = at;
        let mut changed_budget = budget;
        match case {
            "symbol" => symbol = Symbol::ETH,
            "tick" => tick = tenths(2),
            "policy" => changed_policy.atr_period += 1,
            "cut" => cut = Ts(at.0 + HOUR),
            _ => changed_budget.max_entries = 1,
        }
        assert!(
            MapStream::restore_snapshot_checked(
                serde_json::from_slice(&saved)?,
                symbol,
                tick,
                &changed_policy,
                limits(),
                cut,
                changed_budget,
            )
            .is_err(),
            "accepted changed {case}"
        );
    }
    let original: serde_json::Value = serde_json::from_slice(&saved)?;
    for case in ["schema", "future", "atr", "zone"] {
        let mut value = original.clone();
        match case {
            "schema" => value["schema"] = serde_json::json!("unsupported"),
            "future" => value["at"] = serde_json::to_value(Ts(at.0 + HOUR))?,
            "zone" => {
                let zones = value["book"]["zones"].as_array_mut().ok_or("zone array")?;
                zones.first_mut().ok_or("fixture requires zone")?["changed"] =
                    serde_json::json!(true);
            }
            _ => {
                let series = value["series"]["series"]
                    .as_array_mut()
                    .ok_or("series array")?;
                let atr = series
                    .iter_mut()
                    .find_map(|s| {
                        s["atr"]
                            .as_array_mut()
                            .and_then(|atr| atr.iter_mut().find(|v| !v.is_null()))
                    })
                    .ok_or("fixture requires ATR")?;
                *atr = serde_json::json!("7ff8000000000000");
            }
        }
        assert!(
            MapStream::restore_snapshot_checked(
                serde_json::from_value(value)?,
                Symbol::BTC,
                tenths(1),
                &policy,
                limits(),
                at,
                budget,
            )
            .is_err(),
            "accepted corrupt {case}"
        );
    }
    let PeriodBars { d1, .. } = period_bars()?;
    let period_at = day(2026, 9, 21)?;
    let mut period = MapStream::new(Symbol::BTC, tenths(1), &policy, limits())?;
    period.apply_closed(closed_by(&d1, period_at)?, period_at)?;
    let mut value = serde_json::to_value(period.capture_snapshot_checked(period_at)?)?;
    let scheduled = value["timeline"]["scheduled"]
        .as_array_mut()
        .ok_or("scheduled array")?;
    assert!(
        !scheduled.is_empty(),
        "fixture requires calendar retirement"
    );
    scheduled.clear();
    assert!(
        MapStream::restore_snapshot_checked(
            serde_json::from_value(value)?,
            Symbol::BTC,
            tenths(1),
            &policy,
            limits(),
            period_at,
            budget,
        )
        .is_err(),
        "accepted missing calendar retirements"
    );
    Ok(())
}
