//! Card rank: the first-match total function of STRATEGY §4 STATE-03 (ARCHITECTURE §1-3
//! "rank(first-match 전함수)" row; PLAN I25 C40-08, T75 · T109). No IO.
//!
//! [`evaluate_rank`] implements the STATE-03 table verbatim for `map_bias = UP` and the row-2
//! `NEUTRAL` case; the `DOWN` rows (STRATEGY "3′~5′") are produced by [`reflect`], not written out
//! a second time (rule 5. same input shape, mirrored assignment) — see "Decisions (canon silent)".
//!
//! Row precedence (first match wins):
//! 1. `hazard = HIGH ∨ map_bias_source = TRANSITION ∨ tf_conflict` → all four kinds SECONDARY.
//! 2. `map_bias = NEUTRAL` → SB, RF PRIMARY; SX, RB SECONDARY.
//! 3. `map_bias = UP ∧ health ≠ HEALTHY` (i.e. `∈ {WEAKENING, BROKEN, UNKNOWN}`) → all SECONDARY.
//! 4. `map_bias = UP ∧ health = HEALTHY ∧ (maturity = EXHAUSTED ∨ (maturity = LATE ∧ near_major))`
//!    → RF PRIMARY, SB/SX/RB SECONDARY.
//! 5. `map_bias = UP ∧ health = HEALTHY`, everything else (`EARLY`, `MID`, `UNKNOWN`, or
//!    `LATE ∧ ¬near_major`) → SB, RB PRIMARY; SX, RF SECONDARY. `UNKNOWN` maturity falls here
//!    because it matches neither row 4 condition, which is exactly "treated as MID" (STRATEGY says
//!    so explicitly for row 5; no separate normalization step is needed).
//! 6. Rows 3′–5′ (`map_bias = DOWN`): same row conditions as 3–5 with `DOWN` in place of `UP`, and
//!    the same-kind result [`reflect`]ed (SB↔RF, SX↔RB).
//!
//! Decisions (canon silent):
//! - **Reflection pairing, lead decision 2026-09-26.** STRATEGY §4 STATE-03 row "3′~5′" reads "DOWN:
//!   3~5의 완전한 미러(SB↔SX, RB↔RF, MAJOR 저항↔지지)". Taken as a literal per-kind swap (SB↔SX,
//!   RB↔RF), row 4's exhausted-uptrend-near-MAJOR-resistance PRIMARY (RF) would become, for an
//!   exhausted downtrend near MAJOR support, RB PRIMARY — a resistance-breakout-long card, which
//!   fits neither "MAJOR 저항↔지지" (resistance↔support) nor a fade of the support. Pairing SB↔RF
//!   and SX↔RB instead — support↔resistance (`approach_side`), long↔short (`side`) — gives, for the
//!   same case, SB PRIMARY: the fade off MAJOR support (a support-bounce long card), which is what
//!   "MAJOR 저항↔지지" describes. Row 5's reflection is identical under either pairing (SX, RF
//!   PRIMARY both ways), so this only disambiguates row 4/4′. [`reflect`] uses SB↔RF, SX↔RB.
//! - **Row 2 and rows 3–5 apply to every `map_bias_source`, not only the source the STRATEGY prose
//!   names for it** (row 2 names RANGE, rows 3–5 implicitly assume D1/W1) — required by rule 5 (a
//!   total function over every enum combination, including ones that cannot arise operationally,
//!   e.g. `map_bias = UP` with `map_bias_source = RANGE`). `map_bias_source` only matters through
//!   row 1's `TRANSITION` check.
use crypto_domain::scenario::CardKind;
use crypto_domain::trend::{Hazard, Health, MapBias, MapBiasSource, Maturity, Rank};

/// The STATE-03 rank inputs (STRATEGY §4 STATE-03; the per-card `TF_CONFLICT` tag is carried
/// separately, ARCHITECTURE §2 `ScenarioCard.tags`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RankInput {
    pub map_bias: MapBias,
    pub map_bias_source: MapBiasSource,
    /// The card's sTF `TrendContext.health` (STATE-01 ③).
    pub health: Health,
    pub maturity: Maturity,
    pub near_major: bool,
    pub hazard: Hazard,
    pub tf_conflict: bool,
}

/// SB↔RF, SX↔RB — the reflection this module uses for the DOWN rows (see module doc "Decisions").
const fn reflect(kind: CardKind) -> CardKind {
    match kind {
        CardKind::SB => CardKind::RF,
        CardKind::RF => CardKind::SB,
        CardKind::SX => CardKind::RB,
        CardKind::RB => CardKind::SX,
    }
}

/// Rows 3–5 as written for `map_bias = UP`; the caller reflects `kind` first for `DOWN`.
fn rank_uptrend(kind: CardKind, health: Health, maturity: Maturity, near_major: bool) -> Rank {
    if health != Health::Healthy {
        // Row 3: UP ∧ health ∈ {WEAKENING, BROKEN, UNKNOWN}.
        return Rank::Secondary;
    }
    let exhausted_or_late_near_major =
        maturity == Maturity::Exhausted || (maturity == Maturity::Late && near_major);
    if exhausted_or_late_near_major {
        // Row 4.
        match kind {
            CardKind::RF => Rank::Primary,
            CardKind::SB | CardKind::SX | CardKind::RB => Rank::Secondary,
        }
    } else {
        // Row 5: EARLY, MID, UNKNOWN, or LATE ∧ ¬near_major.
        match kind {
            CardKind::SB | CardKind::RB => Rank::Primary,
            CardKind::SX | CardKind::RF => Rank::Secondary,
        }
    }
}

/// STRATEGY §4 STATE-03 rank, first-match, total over every input combination (rule 5; T75).
pub fn evaluate_rank(input: RankInput, kind: CardKind) -> Rank {
    evaluate_rank_with(input, kind, Rank::Primary)
}

/// [`evaluate_rank`] with the row-2 rank of SB · RF under `map_bias_source = RANGE`
/// (`ScenarioPolicy::range_rejection_rank`: D-37 PRIMARY; ablation ⑱ SECONDARY). Every other row
/// and source is unchanged.
pub fn evaluate_rank_with(input: RankInput, kind: CardKind, range_rejection: Rank) -> Rank {
    // HIGH or worse: CONFIRMED (an ACCEPT against the trend on the defending zone) is the stronger
    // reversal evidence and must not read as LOW (2026-10-14 pre-shadow review G-3).
    if input.hazard >= Hazard::High
        // TURN (D-1 ①) is a transition D1's structure has not confirmed: row 1 as TRANSITION.
        || matches!(
            input.map_bias_source,
            MapBiasSource::Transition | MapBiasSource::Turn
        )
        || input.tf_conflict
    {
        // Row 1.
        return Rank::Secondary;
    }
    match input.map_bias {
        MapBias::Neutral => match kind {
            // Row 2 (⑱: RANGE-sourced SB · RF at the policy's rank).
            CardKind::SB | CardKind::RF if input.map_bias_source == MapBiasSource::Range => {
                range_rejection
            }
            CardKind::SB | CardKind::RF => Rank::Primary,
            CardKind::SX | CardKind::RB => Rank::Secondary,
        },
        MapBias::Up => rank_uptrend(kind, input.health, input.maturity, input.near_major),
        MapBias::Down => rank_uptrend(
            reflect(kind),
            input.health,
            input.maturity,
            input.near_major,
        ),
    }
}
