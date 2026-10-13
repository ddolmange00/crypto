//! Lossless restore preserves frozen floats and still enters native checked constructors.
use std::collections::{BTreeMap, BTreeSet};

use crypto_domain::envelope::Provenance;
use crypto_domain::ids::{
    ArtifactId, CardId, Digest32, EpisodeId, LevelId, LevelTrackId, RecipeId, RecipeVersion,
    Revision, TouchId, ViewId, canonical_digest,
};
use crypto_domain::level::{AnchorLine, EpisodeGeom, EpisodeGeomFields, StructuralRole};
use crypto_domain::num::{Px, Rate, Ts};
use crypto_domain::scenario::{
    AnchorStrength, CardKind, CardPin, CardTag, CardVariant, EntryStage, EvidenceItem,
    EvidenceSource, EvidenceStance, FirstTargetRef, ScenarioCard, ScenarioCardFields,
    ScenarioLifecycle, SecondTarget, Targets, ZoneBand,
};
use crypto_domain::snapshot::{EpisodeGeomSnapshot, ScenarioCardSnapshot, SnapshotLimits};
use crypto_domain::strategy::{PackageKey, Primitive};
use crypto_domain::strategy_activation::PackagePin;
use crypto_domain::symbol::{Side, Symbol};
use crypto_domain::time::Tf;
use crypto_domain::trend::{Alignment, ApproachCharacter, MapBiasSource, Rank};

type Fallible<T> = Result<T, Box<dyn std::error::Error>>;
const LIMITS: SnapshotLimits = SnapshotLimits {
    max_entries: 64,
    max_string_bytes: 1024,
};

#[test]
fn trend_rooms_keep_sub_e8_distance_bits_and_refuse_invalid_distances() -> Fallible<()> {
    use crypto_domain::snapshot::TrendContextSnapshot;
    use crypto_domain::trend::{
        Direction, Hazard, Health, Location, MapBias, Maturity, Room, TrendContext,
    };
    let original = TrendContext {
        tf: Tf::H4,
        direction: Direction::Up,
        location: Location {
            room_up: Some(Room {
                atr_units_f64: 0.1 + f64::EPSILON,
                cost_units_f64: std::f64::consts::PI,
            }),
            room_down: Some(Room {
                atr_units_f64: -0.0,
                cost_units_f64: f64::from_bits(1),
            }),
            near_major: true,
        },
        health: Health::Healthy,
        maturity: Maturity::Mid,
        hazard: Hazard::Low,
        map_bias: MapBias::Up,
        map_bias_source: MapBiasSource::D1,
        flow: Direction::Down,
    };
    let source = TrendContextSnapshot::capture(&original);
    let normal: TrendContext = serde_json::from_slice(&serde_json::to_vec(&original)?)?;
    assert_ne!(
        TrendContextSnapshot::capture(&normal),
        source,
        "display wire loses room precision"
    );
    let decoded: TrendContextSnapshot = serde_json::from_slice(&serde_json::to_vec(&source)?)?;
    canonical_digest("crypto.v3.TrendSnapshotTest.v1", &decoded)?;
    assert_eq!(
        TrendContextSnapshot::capture(&decoded.restore_checked()?),
        source
    );
    for invalid in [f64::NAN, f64::INFINITY, -1.0] {
        let mut bad = source;
        bad.room_up.as_mut().ok_or("room")?.atr_units_bits = invalid.to_bits();
        assert!(bad.restore_checked().is_err());
    }
    Ok(())
}

fn geometry(a: f64) -> Fallible<EpisodeGeom> {
    Ok(EpisodeGeom::try_from(EpisodeGeomFields {
        lo: Px(100),
        hi: Px(120),
        mid: Px(110),
        eps: Px(1),
        a_f64: a,
    })?)
}

fn card(score: f64) -> Fallible<ScenarioCard> {
    let view_id = ViewId {
        level_id: LevelId(42),
        sub_index: 3,
    };
    Ok(ScenarioCard::try_from(ScenarioCardFields {
        card_id: CardId(u64::MAX),
        revision: Revision(7),
        symbol: Symbol::BTC,
        scenario_tf: Tf::H4,
        view_id,
        track_id: LevelTrackId(19),
        episode_id: EpisodeId(5),
        touch_id: Some(TouchId(23)),
        structural_role: StructuralRole::Support,
        side: Side::Long,
        kind: CardKind::SB,
        variant: CardVariant::SbR,
        lifecycle: ScenarioLifecycle::Triggered,
        alignment: Alignment::With,
        map_bias_source: MapBiasSource::D1,
        rank: Rank::Secondary,
        approach_character: Some(ApproachCharacter::Orderly),
        evidence_score_f64: score,
        calibrated_probability: Some(Rate(75_000_000)),
        anchor_zone: ZoneBand {
            lo: Px(100),
            hi: Px(120),
        },
        pinned_geometry: Some(geometry(f64::from_bits(1.0_f64.to_bits() + 1))?),
        anchor_strength: Some(AnchorStrength {
            top_tf: Tf::D1,
            members: 3,
            swing_members: 2,
        }),
        anchor_line: Some(AnchorLine::Ema20),
        stages: vec![EntryStage::Scout, EntryStage::Conviction],
        thesis_px: Px(95),
        emergency_px: Px(90),
        targets: Targets {
            t1: FirstTargetRef::View { view_id },
            t1_near: Px(140),
            t2: SecondTarget::BlueSky {
                virtual_px: Px(170),
            },
        },
        net_room_r: Rate(95_000_000),
        allowed_recipes: vec![RecipeId("RECIPE_A".into())],
        supporting_evidence: vec![EvidenceItem {
            source: EvidenceSource::Rf3,
            stance: EvidenceStance::Supporting,
            provenance: Provenance::CModelled,
            available_at: Ts(8),
        }],
        conflicting_evidence: vec![EvidenceItem {
            source: EvidenceSource::Cvd,
            stance: EvidenceStance::Conflicting,
            provenance: Provenance::BReconstructed,
            available_at: Ts(9),
        }],
        tags: BTreeSet::from([CardTag::TfConflict, CardTag::Gapped]),
        ttl_bars: 24,
        pin: CardPin {
            package: Some(Box::new(PackagePin {
                key: PackageKey {
                    id: "PKG_A".into(),
                    version: "1.2.3".into(),
                },
                content_hash: Digest32([1; 32]),
                ir_hash: Digest32([2; 32]),
                ir_schema: "ir.v1".into(),
                engine_version: "engine.v47".into(),
                primitive_versions: BTreeMap::from([
                    (Primitive::Map, "map.v9".into()),
                    (Primitive::Entry, "entry.v2".into()),
                ]),
                common_policy_hash: Digest32([3; 32]),
                policy_fingerprint: Digest32([4; 32]),
                config_hash: Digest32([5; 32]),
                registry_generation: 8,
            })),
            map_revision: Revision(11),
            recipe_versions: vec![RecipeVersion {
                recipe_id: RecipeId("RECIPE_A".into()),
                version: "1.0".into(),
            }],
            config_hash: Digest32([6; 32]),
            emergency_px: Px(90),
            calibration_artifact_id: Some(ArtifactId("calibration.v4".into())),
        },
        created_at: Ts(2),
        revised_at: Ts(10),
    })?)
}

#[test]
fn geometry_json_and_canonical_checkpoint_keep_every_float_bit() -> Fallible<()> {
    for value in [
        f64::from_bits(1),
        f64::MIN_POSITIVE,
        1.0 + f64::EPSILON,
        std::f64::consts::PI,
        f64::MAX,
    ] {
        let original = geometry(value)?;
        let snapshot = EpisodeGeomSnapshot::capture(&original);
        let json = serde_json::to_vec(&snapshot)?;
        let decoded: EpisodeGeomSnapshot = serde_json::from_slice(&json)?;
        canonical_digest("crypto.v3.EpisodeSnapshotTest.v1", &decoded)?;
        let restored = decoded.restore_checked()?;
        assert_eq!(restored.a_f64.to_bits(), value.to_bits());
        assert_eq!(EpisodeGeomSnapshot::capture(&restored), snapshot);
    }
    let wire = serde_json::to_value(geometry(1.25)?)?;
    assert_eq!(wire["a_f64"], serde_json::json!(125_000_000));
    assert!(wire.get("a_bits").is_none());
    Ok(())
}

#[test]
fn full_card_roundtrip_keeps_nested_pins_evidence_and_signed_zero() -> Fallible<()> {
    for score in [
        -0.0,
        f64::from_bits(1),
        0.1 + f64::EPSILON,
        -std::f64::consts::PI,
        f64::MAX,
    ] {
        let original = card(score)?;
        let snapshot = ScenarioCardSnapshot::capture(&original);
        let json = serde_json::to_vec(&snapshot)?;
        let decoded: ScenarioCardSnapshot = serde_json::from_slice(&json)?;
        canonical_digest("crypto.v3.ScenarioSnapshotTest.v1", &decoded)?;
        let restored = decoded.restore_checked_with_limits(LIMITS)?;
        assert_eq!(restored.evidence_score_f64.to_bits(), score.to_bits());
        assert_eq!(ScenarioCardSnapshot::capture(&restored), snapshot);
        assert_eq!(restored.branch(), original.branch());
        assert_eq!(restored.approach_side(), original.approach_side());
    }
    // The existing e8 normal form still rounds, while the checkpoint preserves the original.
    let original = card(0.1 + f64::EPSILON)?;
    let normal = serde_json::to_value(&original)?;
    assert_eq!(normal["evidence_score_f64"], serde_json::json!(10_000_000));
    assert!(normal.get("evidence_score_bits").is_none());
    let decoded: ScenarioCard = serde_json::from_value(normal)?;
    assert_ne!(
        decoded.evidence_score_f64.to_bits(),
        original.evidence_score_f64.to_bits()
    );
    assert_ne!(
        decoded.pinned_geometry.ok_or("geometry")?.a_f64.to_bits(),
        original.pinned_geometry.ok_or("geometry")?.a_f64.to_bits()
    );
    Ok(())
}

#[test]
fn restored_geometry_rejects_invalid_band_epsilon_and_nonfinite_bits() -> Fallible<()> {
    let valid = EpisodeGeomSnapshot::capture(&geometry(1.0)?);
    let corruptions: &[fn(&mut EpisodeGeomSnapshot)] = &[
        |state| state.mid = Px(121),
        |state| state.lo = Px(130),
        |state| state.eps = Px(0),
        |state| state.a_bits = 0.0_f64.to_bits(),
        |state| state.a_bits = (-1.0_f64).to_bits(),
        |state| state.a_bits = f64::NAN.to_bits(),
        |state| state.a_bits = f64::INFINITY.to_bits(),
    ];
    for corrupt in corruptions {
        let mut candidate = valid;
        corrupt(&mut candidate);
        assert!(candidate.restore_checked().is_err());
    }
    Ok(())
}

#[test]
fn card_restore_rejects_incoherent_identity_pit_and_nested_geometry() -> Fallible<()> {
    let valid = ScenarioCardSnapshot::capture(&card(0.25)?);
    let corruptions: &[fn(&mut ScenarioCardSnapshot)] = &[
        |state| state.side = Side::Short,
        |state| state.variant = CardVariant::RfR,
        |state| state.scenario_tf = Tf::M1,
        |state| state.touch_id = None,
        |state| state.pinned_geometry.as_mut().unwrap().a_bits = f64::NEG_INFINITY.to_bits(),
        |state| state.evidence_score_bits = f64::NAN.to_bits(),
        |state| state.evidence_score_bits = f64::INFINITY.to_bits(),
        |state| state.emergency_px = state.thesis_px,
        |state| state.stages.push(EntryStage::Scout),
        |state| state.ttl_bars = 0,
        |state| state.supporting_evidence[0].available_at = Ts(11),
        |state| state.supporting_evidence[0].stance = EvidenceStance::Conflicting,
        |state| state.conflicting_evidence[0].source = state.supporting_evidence[0].source,
        |state| state.tags.push(state.tags[0]),
        |state| state.tags.reverse(),
        |state| state.created_at = Ts(11),
    ];
    for corrupt in corruptions {
        let mut candidate = valid.clone();
        corrupt(&mut candidate);
        assert!(candidate.restore_checked().is_err());
    }
    Ok(())
}

#[test]
fn caller_entry_and_text_bounds_cover_nested_package_and_recipe_state() -> Fallible<()> {
    let valid = ScenarioCardSnapshot::capture(&card(0.25)?);
    for limits in [
        SnapshotLimits {
            max_entries: 0,
            ..LIMITS
        },
        SnapshotLimits {
            max_string_bytes: 0,
            ..LIMITS
        },
        SnapshotLimits {
            max_entries: 1,
            ..LIMITS
        },
        SnapshotLimits {
            max_string_bytes: 1,
            ..LIMITS
        },
    ] {
        assert!(valid.clone().restore_checked_with_limits(limits).is_err());
    }
    let mut oversized = valid.clone();
    oversized
        .pin
        .package
        .as_mut()
        .ok_or("package")?
        .engine_version = "x".repeat(LIMITS.max_string_bytes + 1);
    assert!(oversized.restore_checked_with_limits(LIMITS).is_err());
    let mut oversized = valid;
    oversized.pin.recipe_versions =
        vec![oversized.pin.recipe_versions[0].clone(); LIMITS.max_entries + 1];
    assert!(oversized.restore_checked_with_limits(LIMITS).is_err());
    Ok(())
}

#[test]
fn checkpoint_decode_rejects_unknown_fields_malformed_bits_and_ids() -> Fallible<()> {
    let valid = serde_json::to_value(ScenarioCardSnapshot::capture(&card(0.25)?))?;
    for (key, value) in [
        ("card_id", serde_json::json!("not-an-id")),
        ("symbol", serde_json::json!("DOGEUSDT")),
        ("evidence_score_bits", serde_json::json!("3FF0000000000000")),
        ("unknown", serde_json::json!(1)),
    ] {
        let mut candidate = valid.clone();
        candidate[key] = value;
        assert!(serde_json::from_value::<ScenarioCardSnapshot>(candidate).is_err());
    }
    let mut candidate = valid;
    candidate["pinned_geometry"]["unknown"] = serde_json::json!(1);
    assert!(serde_json::from_value::<ScenarioCardSnapshot>(candidate).is_err());
    Ok(())
}

/// D-66: a card snapshot written before engine v61 (no `anchor_strength`) decodes as `None`, and
/// a `None` field is not serialized, so earlier checkpoint bytes are unchanged.
#[test]
fn anchor_strength_is_optional_in_card_snapshots() -> Fallible<()> {
    let original = card(1.5)?;
    let snapshot = ScenarioCardSnapshot::capture(&original);
    let mut json = serde_json::to_value(&snapshot)?;
    assert_eq!(json["anchor_strength"]["top_tf"], serde_json::json!("D1"));
    json.as_object_mut()
        .ok_or("snapshot object")?
        .remove("anchor_strength");
    let older: ScenarioCardSnapshot = serde_json::from_value(json)?;
    let restored = older.restore_checked_with_limits(LIMITS)?;
    assert_eq!(restored.anchor_strength, None);
    let rewritten = serde_json::to_value(ScenarioCardSnapshot::capture(&restored))?;
    assert!(rewritten.get("anchor_strength").is_none());
    Ok(())
}
