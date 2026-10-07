#[path = "../../crypto-map/tests/producers_fixture/mod.rs"]
mod producers_fixture;

use crypto_domain::bar::{Bar, BarFields, SeriesId, SeriesOrigin};
use crypto_domain::num::{Dur, Px, Rate, Ts, Vol};
use crypto_domain::snapshot::SnapshotLimits;
use crypto_domain::symbol::{Symbol, Venue};
use crypto_domain::time::Tf;
use crypto_map::producers::MapReplaySnapshot;
use crypto_map::producers::{MapBars, MapReplay};
use crypto_runtime::dump::book::BarBook;
use crypto_runtime::dump::facts::{FactsMemo, FactsMemoSnapshot};
use crypto_runtime::dump::map_close::{FactsSource, MapSettings, ReplayGroup, build_map_line_from};
use crypto_runtime::dump::{UnreadKind, UnreadSpan};
use producers_fixture::{HOUR, SwingFixture, TestResult, input, no_bars, tenths, vp_policy};

const LIMITS: SnapshotLimits = SnapshotLimits {
    max_entries: 100_000,
    max_string_bytes: 1_000_000,
};

struct Artifact<'a>(&'a MapReplaySnapshot);
impl serde::Serialize for Artifact<'_> {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.0.serialize_artifact(serializer)
    }
}
struct LoadedArtifact(MapReplaySnapshot);
impl<'de> serde::Deserialize<'de> for LoadedArtifact {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        MapReplaySnapshot::deserialize_artifact(deserializer).map(Self)
    }
}
struct BoundedReplay(SnapshotLimits, bool);
impl<'de> serde::de::DeserializeSeed<'de> for BoundedReplay {
    type Value = MapReplaySnapshot;
    fn deserialize<D: serde::Deserializer<'de>>(self, d: D) -> Result<Self::Value, D::Error> {
        if self.1 {
            MapReplaySnapshot::deserialize_snapshot_with_limits(d, self.0)
        } else {
            MapReplaySnapshot::deserialize_artifact_with_limits(d, self.0)
        }
    }
}
fn decode_bounded(
    bytes: &[u8],
    limits: SnapshotLimits,
    native: bool,
) -> Result<MapReplaySnapshot, serde_json::Error> {
    use serde::de::DeserializeSeed;
    let mut d = serde_json::Deserializer::from_slice(bytes);
    let value = BoundedReplay(limits, native).deserialize(&mut d)?;
    d.end()?;
    Ok(value)
}

// Recreate the already supported private positional lineage from canonical native fields,
// independently of the new carry writer. This is a small fixture, never operating history.
fn legacy_lineage_wire(
    lineage: &serde_json::Value,
) -> Result<serde_json::Value, Box<dyn std::error::Error>> {
    use serde_json::{Value, json};
    let code = |value: &Value, names: &[&str]| -> Result<usize, Box<dyn std::error::Error>> {
        names
            .iter()
            .position(|name| value.as_str() == Some(*name))
            .ok_or_else(|| "legacy fixture enum".into())
    };
    let bits = |value: &Value| -> Result<u64, Box<dyn std::error::Error>> {
        Ok(u64::from_str_radix(
            value.as_str().ok_or("native hex bits")?,
            16,
        )?)
    };
    let tf = |value: &Value| code(value, &["M1", "M5", "M15", "H1", "H4", "D1", "W1", "MO1"]);
    let producer = |value: &Value| {
        code(
            value,
            &["SWING_PIVOT", "VOLUME_PROFILE", "PERIOD_LEVEL", "NAKED_POC"],
        )
    };
    let reaction = |value: &Value| -> Result<Value, Box<dyn std::error::Error>> {
        Ok(json!([
            value["at"],
            bits(&value["magnitude"])?,
            value["held"]
        ]))
    };
    let mut records = Vec::new();
    for r in lineage["revisions"].as_array().ok_or("native revisions")? {
        let mut touch_tail = Vec::new();
        for t in r["touches"]["tail"].as_array().ok_or("native touches")? {
            touch_tail.push(json!([bits(&t["touch_id"])?, t["at"]]));
        }
        let reaction_tail = r["reactions"]["tail"]
            .as_array()
            .ok_or("native reactions")?
            .iter()
            .map(reaction)
            .collect::<Result<Vec<_>, _>>()?;
        let mut member_tail = Vec::new();
        for m in r["member_reactions"]["tail"]
            .as_array()
            .ok_or("native members")?
        {
            member_tail.push(json!([
                tf(&m["tf"])?,
                code(&m["kind"], &["HIGH", "LOW", "CENTER"])?,
                m["anchor"],
                m["formed_at"],
                reaction(&m["reaction"])?
            ]));
        }
        let held = if r["held"].is_null() {
            Value::Null
        } else {
            json!([
                code(&r["held"]["direction"], &["Up", "Down"])?,
                r["held"]["held_at"],
                r["held"]["intact"]
            ])
        };
        records.push(json!([
            bits(&r["level_id"])?,
            bits(&r["revision"])?,
            code(&r["symbol"], &["BTC", "ETH", "SOL", "XRP", "BNB"])?,
            producer(&r["producer"])?,
            tf(&r["tf"])?,
            r["lo"],
            r["hi"],
            r["mid"],
            r["formed_at"],
            r["confirmed_at"],
            r["available_at"],
            [r["touches"]["prefix"], touch_tail],
            [r["reactions"]["prefix"], reaction_tail],
            code(&r["role"], &["SUPPORT", "RESISTANCE"])?,
            bits(&r["reaction_x_hold"])?,
            r["touch_fatigue"],
            r["recency"],
            r["blocking"],
            code(&r["grade"], &["MAJOR", "MINOR"])?,
            [r["member_reactions"]["prefix"], member_tail],
            held,
            r["dissolved"]
        ]));
    }
    Ok(json!([
        lineage["encoding"],
        bits(&lineage["level_id"])?,
        producer(&lineage["producer"])?,
        records
    ]))
}

#[test]
fn original_timeline_cursor_and_raw_replay_book_survive_json() -> TestResult {
    let fixture = SwingFixture::load()?;
    let bars: Vec<_> = fixture
        .bars
        .iter()
        .enumerate()
        .filter(|(index, _)| *index != 34)
        .map(|(_, bar)| bar.clone())
        .collect();
    let policy = vp_policy();
    let range = input(
        fixture.close(42),
        MapBars {
            h4: &bars,
            ..no_bars()
        },
    );
    let mut original = MapReplay::load(&range, &policy)?;
    let mut restored = MapReplay::load(&range, &policy)?;
    let mut held = Vec::new();
    for index in [29, 30, 33, 35, 36, 38, 42] {
        let at = fixture.close(index);
        let expected = original.apply_through(at)?;
        let actual = restored.apply_through(at)?;
        let rendered = format!("{expected:?}");
        assert_eq!(format!("{actual:?}"), rendered);
        let saved = serde_json::to_vec(&original.capture_snapshot_checked(at)?)?;
        assert_eq!(
            serde_json::to_vec(&restored.capture_snapshot_checked(at)?)?,
            saved
        );
        let legacy: MapReplaySnapshot = serde_json::from_slice(&saved)?;
        let compact = serde_json::to_vec(&Artifact(&legacy))?;
        let loaded: LoadedArtifact = serde_json::from_slice(&compact)?;
        assert_eq!(
            serde_json::to_vec(&loaded.0)?,
            saved,
            "artifact must retain original canonical native history"
        );
        restored = MapReplay::restore_snapshot_checked(loaded.0, &range, &policy, at, LIMITS)?;
        assert_eq!(format!("{:?}", restored.read_restored_facts(at)?), rendered);
        assert_eq!(
            serde_json::to_vec(&restored.capture_snapshot_checked(at)?)?,
            saved
        );
        held.push((expected, rendered));
    }
    assert!(held.iter().any(|(facts, _)| !facts.zones().is_empty()));
    for (facts, rendered) in held {
        assert_eq!(format!("{facts:?}"), rendered);
    }
    Ok(())
}

#[test]
fn compact_replay_preserves_bits_ids_and_rejects_version_slots_codes_and_expansion() -> TestResult {
    let fixture = SwingFixture::load()?;
    let policy = vp_policy();
    // The original producer fixture publishes revisions at 30, 36, 37..40 and 42.
    // Close 42 supplies the real seven-revision lineage used by the delta counterexamples.
    let at = fixture.close(42);
    let range = input(
        fixture.close(42),
        MapBars {
            h4: &fixture.bars,
            ..no_bars()
        },
    );
    let mut original = MapReplay::load(&range, &policy)?;
    original.apply_through(at)?;
    let native = original.capture_snapshot_checked(at)?;
    let wire = serde_json::to_value(Artifact(&native))?;
    let canonical = serde_json::to_value(&native)?;
    let mut old_wire = wire.clone();
    old_wire[1][6][1] = serde_json::Value::Array(
        canonical["book"]["lineages"]
            .as_array()
            .ok_or("native lineages")?
            .iter()
            .map(legacy_lineage_wire)
            .collect::<Result<_, _>>()?,
    );
    let old_bytes = serde_json::to_vec(&old_wire)?;
    let old: LoadedArtifact = serde_json::from_value(old_wire.clone())?;
    assert_eq!(
        serde_json::to_value(&old.0)?,
        canonical,
        "current private positional artifact remains readable"
    );
    MapReplay::restore_snapshot_checked(old.0, &range, &policy, at, LIMITS)?;
    let expanded_count = native.allocation_count().ok_or("native allocation count")?;
    let exact = SnapshotLimits {
        max_entries: expanded_count,
        ..LIMITS
    };
    for (bytes, is_native) in [
        (serde_json::to_vec(&native)?, true),
        (serde_json::to_vec(&wire)?, false),
        (old_bytes, false),
    ] {
        let bounded = decode_bounded(&bytes, exact, is_native)?;
        assert_eq!(serde_json::to_value(&bounded)?, canonical);
        MapReplay::restore_snapshot_checked(bounded, &range, &policy, at, exact)?;
        let error = decode_bounded(
            &bytes,
            SnapshotLimits {
                max_entries: expanded_count - 1,
                ..LIMITS
            },
            is_native,
        )
        .err()
        .ok_or("expanded decode bound must refuse")?;
        assert!(
            error
                .to_string()
                .contains("native history decode entry bound")
        );
    }
    // A valid carried prefix must spend the logical budget before even decoding its tail.
    // The malformed tail makes refusal order observable without allocating a large fixture.
    let zones = canonical["book"]["zones"].as_array().ok_or("zones")?;
    let mut used = zones.len();
    for zone in zones {
        used += zone["members"].as_array().ok_or("zone members")?.len();
        used += zone["touches"].as_array().ok_or("zone touches")?.len();
    }
    let mut prefix_case = None;
    for (li, lineage) in canonical["book"]["lineages"]
        .as_array()
        .ok_or("lineages")?
        .iter()
        .enumerate()
    {
        for (ri, revision) in lineage["revisions"]
            .as_array()
            .ok_or("revisions")?
            .iter()
            .enumerate()
        {
            used += 1;
            for (field, slot) in [("touches", 11), ("reactions", 12), ("member_reactions", 19)] {
                let prefix = usize::try_from(revision[field]["prefix"].as_u64().ok_or("prefix")?)?;
                if prefix > 0 && prefix_case.is_none() {
                    let mut bad = old_wire.clone();
                    bad[1][6][1][li][3][ri][slot][1] =
                        serde_json::json!("must not decode this tail");
                    prefix_case = Some((bad, used + prefix - 1));
                }
                used += prefix + revision[field]["tail"].as_array().ok_or("tail")?.len();
            }
        }
    }
    let (bad, before_tail) = prefix_case.ok_or("real repeated prefix")?;
    let error = decode_bounded(
        &serde_json::to_vec(&bad)?,
        SnapshotLimits {
            max_entries: before_tail,
            ..LIMITS
        },
        false,
    )
    .err()
    .ok_or("prefix must refuse before malformed tail")?;
    assert!(
        error
            .to_string()
            .contains("native history decode entry bound"),
        "{error}"
    );
    // Small, contract-valid native DTO fixture: only earlier revision evidence changes;
    // the final producer revision and its current zone remain the original ones.
    let mut changed_fields = canonical.clone();
    let lineage = changed_fields["book"]["lineages"]
        .as_array_mut()
        .ok_or("native lineages")?
        .iter_mut()
        .find(|lineage| {
            lineage["revisions"]
                .as_array()
                .is_some_and(|rows| rows.len() >= 5)
        })
        .ok_or("fixture needs five native revisions")?;
    let revisions = lineage["revisions"]
        .as_array_mut()
        .ok_or("native revisions")?;
    let mut expanded = Vec::new();
    let mut previous = [Vec::new(), Vec::new()];
    for revision in revisions.iter() {
        let mut current = [Vec::new(), Vec::new()];
        for (index, field) in ["reactions", "member_reactions"].iter().enumerate() {
            let prefix =
                usize::try_from(revision[field]["prefix"].as_u64().ok_or("native prefix")?)?;
            current[index]
                .extend_from_slice(previous[index].get(..prefix).ok_or("native prefix range")?);
            current[index]
                .extend_from_slice(revision[field]["tail"].as_array().ok_or("native tail")?);
        }
        previous.clone_from(&current);
        expanded.push(current);
    }
    let mut member = expanded
        .iter()
        .find_map(|arrays| arrays[1].first())
        .ok_or("fixture member reaction")?
        .clone();
    member["reaction"]["at"] = revisions[0]["available_at"].clone();
    let anchor = member["anchor"].as_i64().ok_or("member anchor")?;
    let mut initial = [Vec::new(), Vec::new()];
    for index in 0..3 {
        let mut next = member.clone();
        next["anchor"] = serde_json::json!(anchor + index);
        next["reaction"]["magnitude"] =
            serde_json::json!(format!("{:016x}", (index as f64).to_bits()));
        initial[0].push(next["reaction"].clone());
        initial[1].push(next);
    }
    expanded[0] = initial;
    expanded[1] = expanded[0].clone();
    expanded[1][0][1]["magnitude"] = serde_json::json!(format!("{:016x}", 1.0f64.to_bits() + 1));
    expanded[1][1][1]["reaction"] = expanded[1][0][1].clone();
    expanded[1][1][1]["anchor"] = serde_json::json!(anchor + 4);
    expanded[2] = expanded[1].clone();
    expanded[2][1].swap(0, 2);
    expanded[3] = expanded[2].clone();
    expanded[3][0].truncate(1);
    expanded[3][1].truncate(1);
    let mut previous = [Vec::new(), Vec::new()];
    for (revision, current) in revisions.iter_mut().zip(expanded) {
        for (index, field) in ["reactions", "member_reactions"].iter().enumerate() {
            let prefix = previous[index]
                .iter()
                .zip(&current[index])
                .take_while(|(before, now)| before == now)
                .count();
            revision[field] = serde_json::json!({
                "prefix": prefix,
                "tail": current[index][prefix..],
            });
        }
        previous = current;
    }
    assert_eq!(revisions[1]["reactions"]["prefix"], 1);
    assert_eq!(revisions[2]["member_reactions"]["prefix"], 0);
    assert_eq!(revisions[3]["reactions"]["prefix"], 1);
    assert_eq!(revisions[3]["reactions"]["tail"], serde_json::json!([]));
    let changed: MapReplaySnapshot = serde_json::from_value(changed_fields.clone())?;
    let expected_count = changed
        .allocation_count()
        .ok_or("changed native allocation")?;
    let changed_exact = SnapshotLimits {
        max_entries: expected_count,
        ..LIMITS
    };
    let bounded = decode_bounded(
        &serde_json::to_vec(&Artifact(&changed))?,
        changed_exact,
        false,
    )?;
    assert_eq!(serde_json::to_value(&bounded)?, changed_fields);
    assert!(
        decode_bounded(
            &serde_json::to_vec(&Artifact(&changed))?,
            SnapshotLimits {
                max_entries: expected_count - 1,
                ..LIMITS
            },
            false
        )
        .is_err()
    );
    let loaded: LoadedArtifact = serde_json::from_slice(&serde_json::to_vec(&Artifact(&changed))?)?;
    assert_eq!(serde_json::to_value(&loaded.0)?, changed_fields);
    assert_eq!(loaded.0.allocation_count(), Some(expected_count));
    MapReplay::restore_snapshot_checked(loaded.0, &range, &policy, at, LIMITS)?;
    for case in [
        "version",
        "arity",
        "extra_slot",
        "type",
        "symbol",
        "float_type",
        "prefix",
        "lineage_version",
        "unknown_mask",
        "first_mask",
        "record_arity",
        "record_extra",
        "bool_bits",
        "u32_bits",
        "mask_type",
    ] {
        let mut bad = wire.clone();
        match case {
            "version" => bad[0] = serde_json::json!(2),
            "arity" => {
                bad[1].as_array_mut().ok_or("map body")?.pop();
            }
            "extra_slot" => bad[1]
                .as_array_mut()
                .ok_or("map body")?
                .push(serde_json::Value::Null),
            "type" => bad[1][3] = serde_json::json!("cursor"),
            "symbol" => bad[1][6][1][0][4][0][3] = serde_json::json!(5),
            "float_type" => bad[1][6][1][0][4][0][15] = serde_json::json!("0000000000000000"),
            "prefix" => bad[1][6][1][0][4][0][12] = serde_json::json!(1_000_000),
            "lineage_version" => {
                bad[1][6][1][0][0] = serde_json::json!("crypto.v3.LineageArtifact.v3")
            }
            "unknown_mask" => bad[1][6][1][0][4][0][0] = serde_json::json!(u64::MAX),
            "first_mask" => bad[1][6][1][0][4][0][0] = serde_json::json!(0),
            "record_arity" => {
                bad[1][6][1][0][4][0]
                    .as_array_mut()
                    .ok_or("carry record")?
                    .pop();
            }
            "record_extra" => bad[1][6][1][0][4][0]
                .as_array_mut()
                .ok_or("carry record")?
                .push(serde_json::Value::Null),
            "bool_bits" => bad[1][6][1][0][4][0][18] = serde_json::json!(2),
            "u32_bits" => bad[1][6][1][0][4][0][16] = serde_json::json!(u64::MAX),
            "mask_type" => bad[1][6][1][0][4][0][0] = serde_json::json!(2.0),
            _ => return Err("fixture case".into()),
        }
        let loaded = serde_json::from_value::<LoadedArtifact>(bad);
        if case == "prefix" {
            assert!(
                MapReplay::restore_snapshot_checked(loaded?.0, &range, &policy, at, LIMITS)
                    .is_err()
            );
        } else {
            assert!(loaded.is_err(), "{case}");
        }
    }
    for bits in [
        0u64,
        1,
        1.0f64.to_bits() + 1,
        (-0.0f64).to_bits(),
        f64::INFINITY.to_bits(),
    ] {
        // Transport retains all native bit patterns; the existing owner rejects nonfinite stats.
        let mut fields = serde_json::to_value(&native)?;
        fields["book"]["lineages"][0]["revisions"][0]["reaction_x_hold"] =
            serde_json::json!(format!("{bits:016x}"));
        let changed: MapReplaySnapshot = serde_json::from_value(fields.clone())?;
        let loaded: LoadedArtifact =
            serde_json::from_slice(&serde_json::to_vec(&Artifact(&changed))?)?;
        assert_eq!(serde_json::to_value(&loaded.0)?, fields);
        if !f64::from_bits(bits).is_finite() {
            assert!(
                MapReplay::restore_snapshot_checked(loaded.0, &range, &policy, at, LIMITS).is_err(),
                "original nonfinite statistic guard remains active"
            );
        }
    }
    let mut fields = serde_json::to_value(&native)?;
    fields["book"]["lineages"][0]["level_id"] = serde_json::json!("ffffffffffffffff");
    fields["book"]["lineages"][0]["revisions"][0]["level_id"] =
        serde_json::json!("ffffffffffffffff");
    let changed: MapReplaySnapshot = serde_json::from_value(fields.clone())?;
    let loaded: LoadedArtifact = serde_json::from_slice(&serde_json::to_vec(&Artifact(&changed))?)?;
    assert_eq!(
        serde_json::to_value(&loaded.0)?,
        fields,
        "u64 IDs retain every bit"
    );
    assert!(
        MapReplay::restore_snapshot_checked(loaded.0, &range, &policy, at, LIMITS).is_err(),
        "original current-zone/lineage identity guard remains active"
    );
    let loaded: LoadedArtifact = serde_json::from_value(wire)?;
    assert!(
        MapReplay::restore_snapshot_checked(
            loaded.0,
            &range,
            &policy,
            at,
            SnapshotLimits {
                max_entries: 1,
                ..LIMITS
            }
        )
        .is_err()
    );
    let expanded = native.allocation_count().ok_or("native allocation count")?;
    let saved = serde_json::to_vec(&Artifact(&native))?;
    let decoded: LoadedArtifact = serde_json::from_slice(&saved)?;
    assert_eq!(decoded.0.allocation_count(), Some(expanded));
    assert!(
        MapReplay::restore_snapshot_checked(
            decoded.0,
            &range,
            &policy,
            at,
            SnapshotLimits {
                max_entries: expanded.checked_sub(1).ok_or("nonempty native history")?,
                ..LIMITS
            }
        )
        .is_err(),
        "carry must not turn full native allocation into its smaller encoded field count"
    );
    Ok(())
}

#[test]
fn replay_refuses_binding_cursor_book_corruption_and_bounds() -> TestResult {
    let fixture = SwingFixture::load()?;
    let policy = vp_policy();
    let range = input(
        fixture.close(42),
        MapBars {
            h4: &fixture.bars,
            ..no_bars()
        },
    );
    let at = fixture.close(38);
    let mut original = MapReplay::load(&range, &policy)?;
    original.apply_through(at)?;
    let saved = serde_json::to_value(original.capture_snapshot_checked(at)?)?;
    for case in ["schema", "cursor", "unscaled", "zone", "reaction", "held"] {
        let mut value = saved.clone();
        match case {
            "schema" => value["schema"] = serde_json::json!("unsupported"),
            "cursor" => value["consumed_batches"] = serde_json::json!(100_000),
            "unscaled" => value["unscaled"] = serde_json::json!(100_000),
            "zone" => value["book"]["zones"][0]["changed"] = serde_json::json!(true),
            "reaction" => {
                let zones = value["book"]["zones"].as_array_mut().ok_or("zones")?;
                let reaction = zones
                    .iter_mut()
                    .find_map(|zone| {
                        zone["members"].as_array_mut().and_then(|members| {
                            members
                                .iter_mut()
                                .find_map(|member| member["reaction"].as_object_mut())
                        })
                    })
                    .ok_or("fixture reaction")?;
                reaction.insert("measured_through".into(), serde_json::json!(100_000));
            }
            _ => {
                let held = value["book"]["zones"]
                    .as_array_mut()
                    .ok_or("zones")?
                    .iter_mut()
                    .find_map(|zone| zone["held"].as_object_mut())
                    .ok_or("fixture held")?;
                held.insert("next_index".into(), serde_json::json!(100_000));
            }
        }
        assert!(
            MapReplay::restore_snapshot_checked(
                serde_json::from_value(value)?,
                &range,
                &policy,
                at,
                LIMITS
            )
            .is_err(),
            "accepted {case}"
        );
    }
    let mut changed = fixture.bars.clone();
    let last = changed.last_mut().ok_or("future bar")?;
    let mut fields = last.clone().into_fields();
    fields.volume.0 += 1;
    *last = Bar::try_from(fields)?;
    let changed_range = input(
        range.decision_at,
        MapBars {
            h4: &changed,
            ..no_bars()
        },
    );
    assert!(
        MapReplay::restore_snapshot_checked(
            serde_json::from_value(saved.clone())?,
            &changed_range,
            &policy,
            at,
            LIMITS
        )
        .is_err()
    );
    assert!(
        MapReplay::restore_snapshot_checked(
            serde_json::from_value(saved)?,
            &range,
            &policy,
            at,
            SnapshotLimits {
                max_entries: 1,
                ..LIMITS
            }
        )
        .is_err()
    );
    Ok(())
}

#[test]
fn restored_held_read_requires_consumed_due_batches_but_later_capture_does_not() -> TestResult {
    let fixture = SwingFixture::load()?;
    let policy = vp_policy();
    let range = input(
        fixture.close(42),
        MapBars {
            h4: &fixture.bars,
            ..no_bars()
        },
    );
    let mut replay = MapReplay::load(&range, &policy)?;
    replay.apply_through(fixture.close(30))?;
    // A later enclosing checkpoint may retain a cleared memo at an earlier producer cut.
    let at = fixture.close(38);
    let saved = replay.capture_snapshot_checked(at)?;
    let mut restored = MapReplay::restore_snapshot_checked(saved, &range, &policy, at, LIMITS)?;
    assert!(
        restored.read_restored_facts(at).is_err(),
        "stale book cannot claim completed later read"
    );
    assert!(restored.read_restored_facts(fixture.close(30)).is_ok());
    assert_eq!(
        format!("{:?}", restored.apply_through(at)?),
        format!("{:?}", replay.apply_through(at)?)
    );
    Ok(())
}

fn history() -> Result<BarBook, Box<dyn std::error::Error>> {
    let mut book = BarBook::new(Venue::BinanceUm, Symbol::BTC)?;
    for minute in 0i64..48 * 60 {
        let base = 1000 + (minute / 60 % 6 - 3).abs() * 20;
        book.apply_minute(Bar::try_from(BarFields {
            series_id: SeriesId {
                venue: Venue::BinanceUm,
                symbol: Symbol::BTC,
                origin: SeriesOrigin::Native,
            },
            tf: Tf::M1,
            open_time: Ts(minute * Dur::MINUTE.0),
            open: tenths(base),
            close: tenths(base),
            high: tenths(base + 5),
            low: tenths(base - 5),
            volume: Vol(100_000_000),
            finalized: true,
            bar_source_revision: 0,
            late: false,
        })?)?;
    }
    book.materialize_through(Ts(48 * HOUR))?;
    Ok(book)
}

#[test]
fn borrowed_memo_preserves_held_clear_timing_and_binds_unread_future_history() -> TestResult {
    let book = history()?;
    let mut policy = vp_policy();
    policy.min_history.d1 = Some(0);
    let settings = MapSettings {
        venue: Venue::BinanceUm,
        symbol: Symbol::BTC,
        stf: Tf::H1,
        tick: Px(1),
        warm_up_months: 0,
        policy: &policy,
        with_members: true,
        lsm_eps_k: Rate(10_000_000),
    };
    let mut original = FactsMemo::new(ReplayGroup::new(&book, &settings, Ts(0), Ts(48 * HOUR)));
    let mut restored = FactsMemo::new(ReplayGroup::new(&book, &settings, Ts(0), Ts(48 * HOUR)));
    let unloaded = original.capture_snapshot_checked(Ts(0))?;
    restored = restored.prepare_snapshot_checked(unloaded, Ts(0), LIMITS)?;
    for hour in [12, 18, 24, 30, 36, 48] {
        let at = Ts(hour * HOUR);
        let expected =
            build_map_line_from(&book, &settings, at, &mut FactsSource::Memo(&mut original));
        let actual =
            build_map_line_from(&book, &settings, at, &mut FactsSource::Memo(&mut restored));
        assert_eq!(serde_json::to_vec(&actual)?, serde_json::to_vec(&expected)?);
        let saved = original.capture_snapshot_checked(at)?;
        assert!(
            saved.replay.is_some(),
            "fixture must exercise loaded native replay"
        );
        let wire = serde_json::to_vec(&saved)?;
        restored = restored.prepare_snapshot_checked(serde_json::from_slice(&wire)?, at, LIMITS)?;
        assert_eq!(
            serde_json::to_vec(&restored.capture_snapshot_checked(at)?)?,
            wire
        );
        let again =
            build_map_line_from(&book, &settings, at, &mut FactsSource::Memo(&mut restored));
        assert_eq!(serde_json::to_vec(&again)?, serde_json::to_vec(&expected)?);
        assert_eq!(
            original.group_mut().take_load_us(),
            restored.group_mut().take_load_us()
        );
        original.clear();
        restored.clear();
    }
    let saved = original.capture_snapshot_checked(Ts(48 * HOUR))?;
    let mut changed = history()?;
    changed.record_unread(UnreadSpan {
        t0_us: 49 * HOUR,
        t1_us: 50 * HOUR,
        kind: UnreadKind::Refused,
        reason: "future trusted metadata changed".into(),
    })?;
    let other = FactsMemo::new(ReplayGroup::new(&changed, &settings, Ts(0), Ts(48 * HOUR)));
    assert!(
        other
            .prepare_snapshot_checked(saved, Ts(48 * HOUR), LIMITS)
            .is_err()
    );
    let mut corrupt: FactsMemoSnapshot = restored.capture_snapshot_checked(Ts(48 * HOUR))?;
    corrupt.held_at = Some(Ts(49 * HOUR));
    assert!(
        restored
            .prepare_snapshot_checked(corrupt, Ts(48 * HOUR), LIMITS)
            .is_err()
    );
    Ok(())
}
