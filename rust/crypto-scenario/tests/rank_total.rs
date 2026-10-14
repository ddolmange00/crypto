//! Card rank total function (STRATEGY §4 STATE-03; PLAN I25 C40-08, T75 · T109).
use crypto_domain::scenario::CardKind;
use crypto_domain::trend::{Hazard, Health, MapBias, MapBiasSource, Maturity, Rank};
use crypto_scenario::rank::{RankInput, evaluate_rank};

const ALL_HEALTH: [Health; 4] = [
    Health::Healthy,
    Health::Weakening,
    Health::Broken,
    Health::Unknown,
];
const ALL_MATURITY: [Maturity; 5] = [
    Maturity::Early,
    Maturity::Mid,
    Maturity::Late,
    Maturity::Exhausted,
    Maturity::Unknown,
];
const ALL_MAP_BIAS: [MapBias; 3] = [MapBias::Up, MapBias::Down, MapBias::Neutral];
const ALL_SOURCE: [MapBiasSource; 5] = [
    MapBiasSource::D1,
    MapBiasSource::W1,
    MapBiasSource::Range,
    MapBiasSource::Transition,
    MapBiasSource::Turn,
];
const ALL_HAZARD: [Hazard; 4] = [Hazard::Low, Hazard::Rising, Hazard::High, Hazard::Confirmed];
const ALL_KINDS: [CardKind; 4] = [CardKind::SB, CardKind::SX, CardKind::RB, CardKind::RF];

/// Independent restatement of the STRATEGY §4 STATE-03 table (canon rows, not the implementation):
/// row 1 (hazard HIGH or CONFIRMED ∨ source TRANSITION ∨ tf_conflict) beats everything (CONFIRMED,
/// the opposite ACCEPT after HIGH, is never weaker: 2026-10-14 pre-shadow review G-3); row 2 NEUTRAL; rows 3-5
/// for UP; the reflected 3′-5′ for DOWN (SB↔RF, SX↔RB — lead decision 2026-09-26, `rank.rs` module
/// doc).
fn canon_table(input: RankInput, kind: CardKind) -> Rank {
    use CardKind::{RB, RF, SB, SX};
    use Rank::{Primary, Secondary};

    if input.hazard >= Hazard::High
        || matches!(
            input.map_bias_source,
            MapBiasSource::Transition | MapBiasSource::Turn
        )
        || input.tf_conflict
    {
        return Secondary;
    }
    match input.map_bias {
        MapBias::Neutral => match kind {
            SB | RF => Primary,
            SX | RB => Secondary,
        },
        MapBias::Up => canon_uptrend_row(kind, input.health, input.maturity, input.near_major),
        MapBias::Down => {
            // Reflection: DOWN[kind] = UP-row-value at the reflected kind (SB<->RF, SX<->RB).
            let reflected = match kind {
                SB => RF,
                RF => SB,
                SX => RB,
                RB => SX,
            };
            canon_uptrend_row(reflected, input.health, input.maturity, input.near_major)
        }
    }
}

fn canon_uptrend_row(kind: CardKind, health: Health, maturity: Maturity, near_major: bool) -> Rank {
    use CardKind::{RB, RF, SB, SX};
    use Rank::{Primary, Secondary};

    if health != Health::Healthy {
        return Secondary; // row 3
    }
    if maturity == Maturity::Exhausted || (maturity == Maturity::Late && near_major) {
        // row 4
        return match kind {
            RF => Primary,
            SB | SX | RB => Secondary,
        };
    }
    // row 5 (EARLY, MID, UNKNOWN, LATE ∧ ¬near_major)
    match kind {
        SB | RB => Primary,
        SX | RF => Secondary,
    }
}

/// T75: every (map_bias × source × health × maturity × near_major) combination × 4 kinds yields a
/// value, and it matches an independently written restatement of the canon rows.
#[test]
fn t75_rank_is_total_and_matches_the_canon_table() {
    let mut cases = 0usize;
    for &map_bias in &ALL_MAP_BIAS {
        for &source in &ALL_SOURCE {
            for &health in &ALL_HEALTH {
                for &maturity in &ALL_MATURITY {
                    for &near_major in &[false, true] {
                        for &hazard in &ALL_HAZARD {
                            for &tf_conflict in &[false, true] {
                                let input = RankInput {
                                    map_bias,
                                    map_bias_source: source,
                                    health,
                                    maturity,
                                    near_major,
                                    hazard,
                                    tf_conflict,
                                };
                                for &kind in &ALL_KINDS {
                                    let actual = evaluate_rank(input, kind);
                                    let expected = canon_table(input, kind);
                                    assert_eq!(actual, expected, "{input:?} kind={kind:?}");
                                    cases += 1;
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    assert_eq!(cases, 3 * 4 * 4 * 5 * 2 * 4 * 2 * 4);
}

fn base_input() -> RankInput {
    RankInput {
        map_bias: MapBias::Neutral,
        map_bias_source: MapBiasSource::Range,
        health: Health::Healthy,
        maturity: Maturity::Mid,
        near_major: false,
        hazard: Hazard::Low,
        tf_conflict: false,
    }
}

/// T109: `map_bias_source = TRANSITION` makes all four kinds SECONDARY even with a NEUTRAL/
/// RANGE-like bias (row 1 beats row 2).
#[test]
fn t109_transition_source_beats_neutral_row() {
    let input = RankInput {
        map_bias: MapBias::Neutral,
        map_bias_source: MapBiasSource::Transition,
        ..base_input()
    };
    for kind in ALL_KINDS {
        assert_eq!(evaluate_rank(input, kind), Rank::Secondary, "{kind:?}");
    }
}

/// Row precedence: hazard HIGH overrides an otherwise HEALTHY EARLY UP (which row 5 would make
/// SB/RB PRIMARY).
#[test]
fn hazard_high_beats_a_healthy_early_uptrend() {
    let input = RankInput {
        map_bias: MapBias::Up,
        map_bias_source: MapBiasSource::D1,
        health: Health::Healthy,
        maturity: Maturity::Early,
        near_major: false,
        hazard: Hazard::High,
        tf_conflict: false,
    };
    for kind in ALL_KINDS {
        assert_eq!(evaluate_rank(input, kind), Rank::Secondary, "{kind:?}");
    }
}

/// Row 4: UP, HEALTHY, EXHAUSTED near MAJOR resistance → RF (resistance-fade short) PRIMARY, the
/// other three SECONDARY.
#[test]
fn row4_up_exhausted_makes_rf_primary() {
    let input = RankInput {
        map_bias: MapBias::Up,
        map_bias_source: MapBiasSource::D1,
        health: Health::Healthy,
        maturity: Maturity::Exhausted,
        near_major: true,
        hazard: Hazard::Low,
        tf_conflict: false,
    };
    assert_eq!(evaluate_rank(input, CardKind::RF), Rank::Primary);
    for kind in [CardKind::SB, CardKind::SX, CardKind::RB] {
        assert_eq!(evaluate_rank(input, kind), Rank::Secondary, "{kind:?}");
    }
}

/// Row 4′ (reflection): DOWN, HEALTHY, EXHAUSTED near MAJOR support → SB (support-bounce long)
/// PRIMARY, not RB — the literal SB↔SX/RB↔RF swap the STRATEGY parenthesis reads would give RB,
/// which the module doc's lead decision (2026-09-26) rejects as inconsistent with "MAJOR
/// 저항↔지지".
#[test]
fn row4_reflection_down_exhausted_makes_sb_primary() {
    let input = RankInput {
        map_bias: MapBias::Down,
        map_bias_source: MapBiasSource::D1,
        health: Health::Healthy,
        maturity: Maturity::Exhausted,
        near_major: true,
        hazard: Hazard::Low,
        tf_conflict: false,
    };
    assert_eq!(evaluate_rank(input, CardKind::SB), Rank::Primary);
    for kind in [CardKind::SX, CardKind::RB, CardKind::RF] {
        assert_eq!(evaluate_rank(input, kind), Rank::Secondary, "{kind:?}");
    }
}
