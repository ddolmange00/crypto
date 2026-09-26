//! Card pairs, branch events, variants and the card id (STRATEGY §5 SC-CORE 공통 원칙 "카드 종류
//! 결정 · 분기 · 짝" · 하위 변형 table · 수명표 TRIGGERED / INVALIDATED(PAIR) rows; PLAN I26
//! C50-01, T30 · T60). No IO.
//!
//! - Kind pair from the approach side `a` at APPROACH: ABOVE → SB (REJECTION · LONG) ↔ SX
//!   (ACCEPTANCE · SHORT); BELOW → RF (REJECTION · SHORT) ↔ RB (ACCEPTANCE · LONG). The structural
//!   role never decides the kind.
//! - Branch events: REJECTION = LEVEL_HELD ∨ BREAK_FAIL (the opposite break failing), ACCEPTANCE =
//!   ACCEPT. On a card's track the card's own branch event triggers it; the other branch event is
//!   the partner firing (INVALIDATED(PAIR) when the card has no fill).
//! - Variants: SX-A and RB-R only (SX-C / RB-C are disabled, D-31). SB-R / RF-R at creation, SB-F /
//!   RF-F for the first card of the kind on its track after a ROLE_FLIP to the tested role
//!   (support for SB, resistance for RF); a rejection card triggered by BREAK_FAIL becomes SB-S /
//!   RF-U (the spring / upthrust path), an F card keeps F.
//!
//! Decisions (canon silent):
//! - The variant names the entry path, which is only known at TRIGGERED, so the creation variant
//!   is the R (or F) path and the trigger revision re-labels BREAK_FAIL triggers S / U.
//! - `card_id` = first 8 bytes (big-endian) of `canonical_digest("crypto.v3.scenario.CardId.v1",
//!   {symbol, stf, track_id, kind, consume})`, `u64` ids as 16 hex digits; `consume` = the TOUCH's
//!   `touch_id` (T60 consume key) or, for a card created at LEVEL_APPROACH before a touch, the
//!   approach's `(episode_id, bar close)`. The same input always yields the same id.
use serde::Serialize;

use crypto_domain::error::ContractError;
use crypto_domain::ids::{CardId, EpisodeId, LevelTrackId, TouchId, canonical_digest};
use crypto_domain::level::{ApproachSide, LevelEventKind, StructuralRole};
use crypto_domain::num::Ts;
use crypto_domain::scenario::{Branch, CardKind, CardVariant};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;

const CARD_ID_TAG: &str = "crypto.v3.scenario.CardId.v1";

/// `[rejection, acceptance]` kinds of the pair for approach side `a`.
pub const fn pair_kinds(a: ApproachSide) -> [CardKind; 2] {
    match a {
        ApproachSide::Above => [CardKind::SB, CardKind::SX],
        ApproachSide::Below => [CardKind::RF, CardKind::RB],
    }
}

/// Branch a LevelEvent resolves, if any.
pub const fn event_branch(kind: LevelEventKind) -> Option<Branch> {
    match kind {
        LevelEventKind::LevelHeld | LevelEventKind::BreakFail => Some(Branch::Rejection),
        LevelEventKind::Accept => Some(Branch::Acceptance),
        _ => None,
    }
}

/// What a branch event on the card's track does to the card.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BranchEffect {
    /// The card's own branch fired (ARMED → TRIGGERED).
    Trigger,
    /// The partner's branch fired first.
    PairFired,
}

pub fn evaluate_branch_effect(card: CardKind, event: LevelEventKind) -> Option<BranchEffect> {
    event_branch(event).map(|branch| {
        if branch == card.branch() {
            BranchEffect::Trigger
        } else {
            BranchEffect::PairFired
        }
    })
}

/// Role a flip must have produced for the F variant of `kind`.
const fn flip_role(kind: CardKind) -> Option<StructuralRole> {
    match kind {
        CardKind::SB => Some(StructuralRole::Support),
        CardKind::RF => Some(StructuralRole::Resistance),
        CardKind::SX | CardKind::RB => None,
    }
}

/// Creation variant: F for the first card of the kind after a ROLE_FLIP to its tested role.
pub fn select_creation_variant(
    kind: CardKind,
    last_flip_to: Option<StructuralRole>,
    first_since_flip: bool,
) -> CardVariant {
    let flipped = first_since_flip && last_flip_to.is_some() && last_flip_to == flip_role(kind);
    match (kind, flipped) {
        (CardKind::SB, true) => CardVariant::SbF,
        (CardKind::SB, false) => CardVariant::SbR,
        (CardKind::RF, true) => CardVariant::RfF,
        (CardKind::RF, false) => CardVariant::RfR,
        (CardKind::SX, _) => CardVariant::SxA,
        (CardKind::RB, _) => CardVariant::RbR,
    }
}

/// Variant after the trigger: BREAK_FAIL turns R into S (SB) / U (RF).
pub fn select_triggered_variant(variant: CardVariant, event: LevelEventKind) -> CardVariant {
    match (variant, event) {
        (CardVariant::SbR, LevelEventKind::BreakFail) => CardVariant::SbS,
        (CardVariant::RfR, LevelEventKind::BreakFail) => CardVariant::RfU,
        _ => variant,
    }
}

/// What a card consumed when it was created (T60 consume key).
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Deserialize, Serialize,
)]
pub enum ConsumeKey {
    Touch(TouchId),
    Approach {
        episode_id: EpisodeId,
        bar_close: Ts,
    },
}

fn encode_hex(id: u64) -> String {
    format!("{id:016x}")
}

/// Deterministic `card_id` (module decision).
pub fn compute_card_id(
    symbol: Symbol,
    stf: Tf,
    track_id: LevelTrackId,
    kind: CardKind,
    consume: ConsumeKey,
) -> Result<CardId, ContractError> {
    #[derive(Serialize)]
    #[serde(rename_all = "snake_case")]
    enum ConsumeRepr {
        Touch(String),
        Approach { episode_id: String, bar_close: Ts },
    }
    #[derive(Serialize)]
    struct CardKey {
        symbol: Symbol,
        stf: Tf,
        track_id: String,
        kind: CardKind,
        consume: ConsumeRepr,
    }
    let consume = match consume {
        ConsumeKey::Touch(touch) => ConsumeRepr::Touch(encode_hex(touch.0)),
        ConsumeKey::Approach {
            episode_id,
            bar_close,
        } => ConsumeRepr::Approach {
            episode_id: encode_hex(episode_id.0),
            bar_close,
        },
    };
    let key = CardKey {
        symbol,
        stf,
        track_id: encode_hex(track_id.0),
        kind,
        consume,
    };
    let digest = canonical_digest(CARD_ID_TAG, &key)?;
    let [b0, b1, b2, b3, b4, b5, b6, b7, ..] = digest.0;
    Ok(CardId(u64::from_be_bytes([b0, b1, b2, b3, b4, b5, b6, b7])))
}
