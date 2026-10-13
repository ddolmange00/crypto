//! D-50 15m sTF: a stream that owns a 15m series forms, retires and restores 15m pivots exactly
//! like the batch producers, and a stream without one keeps the pre-D-50 snapshot wire.
use super::*;

/// 15m rows (D-50 fixture, `([open, high, low, close] tenths, volume)`): a 16-bar zigzag around
/// 100.0 for 120 bars, then the same zigzag 50.0 higher. Every top (phase 8) and bottom (phase 0)
/// is a strict confirmed 15m pivot (`map.pivot_k` 15m 3); the first regime's pivots retire one
/// 15m bar after the two-day 15m lookback (193 bars after formation), so its zones dissolve
/// while the second regime keeps live zones.
fn m15_rows() -> Vec<producers_fixture::Row> {
    (0..330)
        .map(|index: i64| {
            let base = if index < 120 { 1000 } else { 1500 };
            let phase = index % 16;
            let mid = base + 10 * if phase <= 8 { phase } else { 16 - phase };
            ([mid - 1, mid + 3, mid - 3, mid + 1], 1)
        })
        .collect()
}

#[test]
fn m15_stream_pivots_retire_and_restore_exact_snapshots() -> TestResult {
    let start = day(2026, 9, 21)?;
    let m15 = build_bars(Tf::M15, start, &m15_rows())?;
    let close = |index: usize| -> Result<Ts, Box<dyn std::error::Error>> {
        Ok(m15.get(index).ok_or("15m fixture index")?.close_time()?)
    };
    // Warm-up, both regimes, the last old-regime top/bottom retirements (formed at bars 104 and
    // 112, retired after bars 296 and 304) and the live second regime.
    let cuts = [20, 21, 60, 119, 120, 200, 296, 297, 304, 305, 329]
        .into_iter()
        .map(close)
        .collect::<Result<Vec<_>, _>>()?;
    let facts = assert_stream_matches_batch(
        MapBars {
            m15: &m15,
            ..no_bars()
        },
        &MapPolicy::v3_initial(),
        &cuts,
    )?;
    let old_regime = tenths(1400);
    let m15_pivots = |facts: &PitFacts, old: bool| {
        facts
            .members()
            .iter()
            .filter(|member| {
                member.tf == Tf::M15
                    && member.source == MemberSource::SwingPivot
                    && (member.anchor < old_regime) == old
            })
            .count()
    };
    let at_200 = &facts[5];
    assert!(
        m15_pivots(at_200, true) > 0,
        "old 15m pivots live at bar 200"
    );
    let last = facts.last().ok_or("last facts")?;
    assert_eq!(m15_pivots(last, true), 0, "old 15m pivots retired");
    assert!(m15_pivots(last, false) > 0, "new 15m pivots live");
    assert!(
        last.zones().iter().any(|zone| zone
            .revisions()
            .last()
            .is_some_and(|revision| revision.dissolved)),
        "a retired 15m zone dissolves (and its frozen cursor restores)"
    );
    Ok(())
}

/// A stream without 15m keeps the pre-D-50 wire: exactly the five map series, no 15m anywhere.
/// The same input on a 15m-owning stream differs only by the sixth (15m) series entry, natively
/// and in the positional artifact, so the five-entry wire is produced by the unchanged path.
#[test]
fn h1_h4_stream_snapshot_wire_is_unchanged_by_the_m15_section() -> TestResult {
    let fixture = SwingFixture::load()?;
    let policy = MapPolicy::v3_initial();
    let at = fixture.close(42);
    let bars = closed_by(&fixture.bars, at)?;
    let mut plain = MapStream::new(Symbol::BTC, tenths(1), &policy, limits())?;
    let mut owning = MapStream::create_with_m15(Symbol::BTC, tenths(1), &policy, limits())?;
    plain.apply_closed(bars, at)?;
    owning.apply_closed(bars, at)?;
    let plain_snapshot = plain.capture_snapshot_checked(at)?;
    let owning_snapshot = owning.capture_snapshot_checked(at)?;
    let plain_wire = serde_json::to_vec(&plain_snapshot)?;
    assert!(
        !String::from_utf8(plain_wire.clone())?.contains("M15"),
        "no 15m section without a 15m sTF"
    );
    let plain_value: serde_json::Value = serde_json::from_slice(&plain_wire)?;
    let mut keys: Vec<&str> = plain_value
        .as_object()
        .ok_or("snapshot object")?
        .keys()
        .map(String::as_str)
        .collect();
    keys.sort_unstable();
    let mut expected_keys = vec![
        "schema",
        "captured_at",
        "symbol",
        "tick",
        "policy",
        "limits",
        "series",
        "book",
        "timeline",
        "at",
        "unscaled",
    ];
    expected_keys.sort_unstable();
    assert_eq!(keys, expected_keys, "no new snapshot field");
    let tfs: Vec<&str> = plain_value["series"]["series"]
        .as_array()
        .ok_or("series array")?
        .iter()
        .map(|series| series["tf"].as_str().unwrap_or_default())
        .collect();
    assert_eq!(tfs, ["MO1", "W1", "D1", "H4", "H1"]);

    // Native: dropping the sixth entry restores the exact five-entry bytes.
    let mut owning_value = serde_json::to_value(&owning_snapshot)?;
    let series = owning_value["series"]["series"]
        .as_array_mut()
        .ok_or("owning series array")?;
    assert_eq!(series.len(), 6);
    let m15 = series.pop().ok_or("15m entry")?;
    assert_eq!(m15["tf"], "M15");
    assert_eq!(m15["bars"].as_array().map(Vec::len), Some(0));
    // `serde_json::Value` maps serialize their keys sorted, the struct in field order: compare the
    // content (the key list above pins the field set and the series order).
    let plain_value_again: serde_json::Value = serde_json::from_slice(&plain_wire)?;
    assert_eq!(owning_value, plain_value_again);

    // Positional artifact `[1, [schema, cut, symbol, tick, policy, limits, series, ...]]`.
    let plain_artifact = serde_json::to_vec(&Artifact(&plain_snapshot))?;
    let mut owning_artifact = serde_json::to_value(Artifact(&owning_snapshot))?;
    let series = owning_artifact[1][6]
        .as_array_mut()
        .ok_or("artifact series slot")?;
    assert_eq!(series.len(), 6);
    series.pop();
    assert_eq!(serde_json::to_vec(&owning_artifact)?, plain_artifact);

    // Five entries restore a stream without 15m; six restore one with it.
    let budget = SnapshotLimits {
        max_entries: 100_000,
        max_string_bytes: 1_000_000,
    };
    let restore = |snapshot: MapStreamSnapshot| {
        MapStream::restore_snapshot_checked(
            snapshot,
            Symbol::BTC,
            tenths(1),
            &policy,
            limits(),
            at,
            budget,
        )
    };
    let restored_plain = restore(serde_json::from_slice(&plain_wire)?)?;
    assert!(!restored_plain.is_tracking_m15());
    assert_eq!(
        serde_json::to_vec(&restored_plain.capture_snapshot_checked(at)?)?,
        plain_wire
    );
    let restored_owning = restore(owning_snapshot.clone())?;
    assert!(restored_owning.is_tracking_m15());
    // A sixth entry that is not 15m is refused.
    let mut wrong = serde_json::to_value(&owning_snapshot)?;
    wrong["series"]["series"][5]["tf"] = serde_json::Value::from("H1");
    assert!(restore(serde_json::from_value(wrong)?).is_err());
    Ok(())
}
