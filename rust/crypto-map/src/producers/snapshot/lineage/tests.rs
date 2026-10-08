//! Contract-valid native revision fixtures exercise lossless histories without producer replay.
//! JSON/artifact roundtrips are runtime-owned; this crate has no serde_json dependency.
use super::*;
use crate::member::AnchorKind;
use crate::producers::HeldDirection;
use crypto_domain::ids::TouchId;
use serde::de::value::{Error as ValueError, MapDeserializer};

type TestResult = Result<(), Box<dyn std::error::Error>>;

fn reaction(magnitude: f64) -> ReactionRecord {
    ReactionRecord {
        at: Ts(5),
        magnitude_f64: magnitude,
        held: true,
    }
}

fn member(index: usize, reaction: ReactionRecord) -> MemberReaction {
    MemberReaction {
        tf: Tf::H4,
        kind: AnchorKind::High,
        anchor: Px(100 + index as i64),
        formed_at: Ts(0),
        reaction,
    }
}

fn zone(
    index: usize,
    touches: Vec<TouchRecord>,
    reactions: Vec<ReactionRecord>,
) -> Result<LevelZone, ProducerError> {
    Ok(LevelZone::try_from(LevelZoneFields {
        level_id: LevelId(7),
        revision: Revision(index as u64),
        symbol: Symbol::BTC,
        producer: LevelProducer::SwingPivot,
        tf: Tf::H4,
        lo: Px(95),
        hi: Px(105),
        mid: Px(100),
        formed_at: Ts(0),
        confirmed_at: Ts(5),
        available_at: Ts(10 + index as i64 * 10),
        touches,
        reactions,
        structural_role: StructuralRole::Resistance,
        role_history: Vec::new(),
        strength: Strength {
            tf_grade: Tf::H4,
            reaction_x_hold_f64: f64::from_bits(1.0f64.to_bits() + 1),
            touch_fatigue: 2,
            recency: Ts(5),
        },
        blocking: true,
        grade: Grade::Major,
    })?)
}

fn native_lineage() -> Result<ZoneLineage, ProducerError> {
    let initial = vec![reaction(0.0), reaction(1.0), reaction(2.0)];
    let mut touches = vec![TouchRecord {
        touch_id: TouchId(11),
        at: Ts(0),
    }];
    let mut reactions = initial;
    let mut members = reactions
        .iter()
        .copied()
        .enumerate()
        .map(|(i, r)| member(i, r))
        .collect::<Vec<_>>();
    let held = Some(HeldFacts {
        direction: HeldDirection::Down,
        held_at: Ts(5),
        intact: true,
    });
    let mut revisions = Vec::new();
    for index in 0..7 {
        match index {
            1 => touches.push(TouchRecord {
                touch_id: TouchId(12),
                at: Ts(15),
            }),
            2 => {
                reactions[1].magnitude_f64 = f64::from_bits(1.0f64.to_bits() + 1);
                members[1].reaction = reactions[1];
                members[1].anchor = Px(104);
            }
            // Index 3 repeats all arrays; member retirement at 4 leaves their first member.
            4 => {
                reactions.truncate(1);
                members.truncate(1);
            }
            // A contract-valid signed-zero bit fixture must survive without display rounding.
            5 => {
                reactions[0].magnitude_f64 = -0.0;
                members[0].reaction = reactions[0];
            }
            6 => members.clear(),
            _ => {}
        }
        let native_zone = if index == 6 {
            // Native dissolution keeps the final live LevelZone geometry/evidence, re-dated.
            let previous: &ZoneRevision = revisions.last().ok_or(ProducerError::Book {
                rule: "test live revision missing",
            })?;
            let mut fields = previous.zone.clone().into_fields();
            fields.revision = Revision(index as u64);
            fields.available_at = Ts(70);
            LevelZone::try_from(fields)?
        } else {
            zone(index, touches.clone(), reactions.clone())?
        };
        revisions.push(ZoneRevision {
            zone: native_zone,
            member_reactions: members.clone(),
            held,
            dissolved: index == 6,
        });
    }
    Ok(ZoneLineage {
        level_id: LevelId(7),
        producer: LevelProducer::SwingPivot,
        revisions,
    })
}

fn assert_native_equal(expected: &ZoneLineage, actual: &ZoneLineage) {
    assert_eq!(
        (actual.level_id, actual.producer),
        (expected.level_id, expected.producer)
    );
    assert_eq!(actual.revisions.len(), expected.revisions.len());
    for (a, e) in actual.revisions.iter().zip(&expected.revisions) {
        assert_eq!(
            (
                a.zone.level_id,
                a.zone.revision,
                a.zone.symbol,
                a.zone.producer,
                a.zone.tf,
                a.zone.lo,
                a.zone.hi,
                a.zone.mid
            ),
            (
                e.zone.level_id,
                e.zone.revision,
                e.zone.symbol,
                e.zone.producer,
                e.zone.tf,
                e.zone.lo,
                e.zone.hi,
                e.zone.mid
            )
        );
        assert_eq!(
            (
                a.zone.formed_at,
                a.zone.confirmed_at,
                a.zone.available_at,
                a.zone.structural_role,
                a.zone.blocking,
                a.zone.grade,
                a.held,
                a.dissolved
            ),
            (
                e.zone.formed_at,
                e.zone.confirmed_at,
                e.zone.available_at,
                e.zone.structural_role,
                e.zone.blocking,
                e.zone.grade,
                e.held,
                e.dissolved
            )
        );
        assert_eq!(a.zone.touches, e.zone.touches);
        assert_eq!(a.zone.role_history.len(), e.zone.role_history.len());
        assert_eq!(
            (
                a.zone.strength.tf_grade,
                a.zone.strength.touch_fatigue,
                a.zone.strength.recency,
                a.zone.strength.reaction_x_hold_f64.to_bits()
            ),
            (
                e.zone.strength.tf_grade,
                e.zone.strength.touch_fatigue,
                e.zone.strength.recency,
                e.zone.strength.reaction_x_hold_f64.to_bits()
            )
        );
        let bits = |rows: &[ReactionRecord]| {
            rows.iter()
                .map(|r| (r.at, r.magnitude_f64.to_bits(), r.held))
                .collect::<Vec<_>>()
        };
        assert_eq!(bits(&a.zone.reactions), bits(&e.zone.reactions));
        let identities = |rows: &[MemberReaction]| {
            rows.iter()
                .map(|r| {
                    (
                        r.tf,
                        r.kind,
                        r.anchor,
                        r.formed_at,
                        r.reaction.at,
                        r.reaction.magnitude_f64.to_bits(),
                        r.reaction.held,
                    )
                })
                .collect::<Vec<_>>()
        };
        assert_eq!(
            identities(&a.member_reactions),
            identities(&e.member_reactions)
        );
    }
}

#[test]
fn append_middle_change_unchanged_shrink_and_dissolution_restore_exact_native_history() -> TestResult
{
    let native = native_lineage()?;
    let saved = LineageSnapshot::capture(&native);
    assert_eq!(saved.revisions[1].touches.prefix, 1);
    assert_eq!(saved.revisions[1].touches.tail.len(), 1);
    assert_eq!(saved.revisions[2].reactions.prefix, 1);
    assert_eq!(saved.revisions[2].member_reactions.prefix, 1);
    assert_eq!(saved.revisions[3].reactions.prefix, 3);
    assert!(saved.revisions[3].reactions.tail.is_empty());
    assert_eq!(saved.revisions[4].reactions.prefix, 1);
    assert!(saved.revisions[4].reactions.tail.is_empty());
    assert_eq!(saved.revisions[5].reactions.prefix, 0);
    assert_eq!(
        saved.revisions[5].reactions.tail[0].magnitude.to_bits(),
        (-0.0f64).to_bits()
    );
    assert_eq!(saved.revisions[6].reactions.prefix, 1);
    assert_eq!(saved.revisions[6].member_reactions.prefix, 0);
    assert!(saved.revisions[6].member_reactions.tail.is_empty());
    let restored = saved.restore(Symbol::BTC, Ts(70))?;
    assert_native_equal(&native, &restored);
    assert_eq!(
        (restored.revisions[6].zone.lo, restored.revisions[6].zone.hi),
        (restored.revisions[5].zone.lo, restored.revisions[5].zone.hi)
    );
    Ok(())
}

#[test]
fn member_identity_change_and_reordering_survive_even_with_identical_reactions() -> TestResult {
    let mut native = native_lineage()?;
    native.revisions.truncate(4);
    for revision in &mut native.revisions[2..] {
        let mut fields = revision.zone.clone().into_fields();
        for reaction in &mut fields.reactions {
            reaction.magnitude_f64 = 1.0;
        }
        revision.zone = LevelZone::try_from(fields)?;
        for member in &mut revision.member_reactions {
            member.reaction.magnitude_f64 = 1.0;
        }
    }
    // Identity order is part of the native revision, independently of equal numeric reactions.
    native.revisions[3].member_reactions.swap(0, 2);
    let saved = LineageSnapshot::capture(&native);
    assert_eq!(saved.revisions[3].member_reactions.prefix, 0);
    assert_native_equal(&native, &saved.restore(Symbol::BTC, Ts(40))?);
    Ok(())
}

#[test]
fn invalid_prefix_versions_and_missing_version_are_refused() -> TestResult {
    let good = LineageSnapshot::capture(&native_lineage()?);
    let mut first = good.clone();
    first.revisions[0].touches.prefix = 1;
    let mut past_end = good.clone();
    past_end.revisions[1].reactions.prefix = 4;
    let mut version = good.clone();
    version.encoding = 1;
    for bad in [first, past_end, version] {
        assert!(bad.allocation_count().is_none());
        assert!(bad.restore(Symbol::BTC, Ts(70)).is_err());
    }
    let empty = std::iter::empty::<(&str, u32)>();
    let decoded = LineageSnapshot::deserialize(MapDeserializer::<_, ValueError>::new(empty));
    assert!(matches!(decoded, Err(error) if error.to_string().contains("encoding")));
    Ok(())
}

#[test]
fn import_allocation_counts_expanded_history_not_small_delta_tails() -> TestResult {
    let native = native_lineage()?;
    let saved = LineageSnapshot::capture(&native);
    let expanded = native
        .revisions
        .iter()
        .fold(native.revisions.len(), |n, r| {
            n + r.zone.touches.len() + r.zone.reactions.len() + r.member_reactions.len()
        });
    let stored = saved.revisions.iter().fold(saved.revisions.len(), |n, r| {
        n + r.touches.tail.len() + r.reactions.tail.len() + r.member_reactions.tail.len()
    });
    assert_eq!(saved.allocation_count(), Some(expanded));
    assert!(expanded > stored);
    // Outer ZoneBook restore uses this expanded count before expanding any revision arrays.
    assert!(saved.allocation_count().is_some_and(|count| count > stored));
    Ok(())
}

#[test]
fn retained_suffix_keeps_absolute_revisions_and_rejects_origin_gap_and_wrap() -> TestResult {
    let mut native = native_lineage()?;
    native.revisions.drain(..4);
    let good = LineageSnapshot::capture(&native);
    assert_eq!(good.encoding, SUFFIX_ENCODING_VERSION);
    assert_native_equal(&native, &good.clone().restore(Symbol::BTC, Ts(70))?);
    let mut downgrade = good.clone();
    downgrade.encoding = PREFIX_ENCODING_VERSION;
    let mut zero = good.clone();
    zero.revisions[0].revision = Revision(0);
    let mut gap = good.clone();
    gap.revisions[1].revision = Revision(6);
    let mut overflow = good.clone();
    overflow.revisions[0].revision = Revision(u64::MAX);
    overflow.revisions[1].revision = Revision(0);
    let mut invented_suffix = LineageSnapshot::capture(&native_lineage()?);
    invented_suffix.encoding = SUFFIX_ENCODING_VERSION;
    for bad in [downgrade, zero, gap, overflow, invented_suffix] {
        assert!(bad.restore(Symbol::BTC, Ts(70)).is_err());
    }
    Ok(())
}
