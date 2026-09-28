//! §19 TEXT classification → card evidence stance (STRATEGY §19 · §18-1 "뉴스(비정형)"; PLAN I38-d
//! C90-20). Pure: the runtime loads the `ClassificationEnvelopeV1` (`replay::context::text_ctx`,
//! §19 durable outbox) and hands this module the body of a `VALID` envelope only — a `FALLBACK`
//! envelope never reaches here (it holds SCOUT/new cards instead, `crypto_campaign::promotion::
//! llm_fallback`, `tags::SymbolCapabilities.text_fallback`).
//!
//! Decisions (canon silent):
//! - `magnitude == 0` ("촉매 없음", §19 enum doc) gives no item, like a below-threshold macro
//!   surprise: a classification without a catalyst is a context read, not a stance.
//! - `direction` MIXED / UNCLEAR gives no item (I13: never launder a mixed/unclear read into a
//!   stance) — only POSITIVE / NEGATIVE (risk-asset framing, §19) name a side.
//! - POSITIVE reads risk-on for the classification's instruments: it SUPPORTS a LONG card and
//!   CONFLICTS with a SHORT card of the same symbol; NEGATIVE is the mirror (the same "risk asset
//!   direction" framing `macro_ctx::regime` and `macro_ctx::surprise` already use).
//! - `risk` and `horizon` are carried on the classification for other consumers (§19 권한: risk =
//!   CRITICAL is a risk-reduce *candidate*, never wired here — a card evidence item is never a
//!   size, gate or automatic exit, I14 · RISK-00 5).
use crypto_domain::scenario::EvidenceStance;
use crypto_domain::semantic::{EventClassificationV1, TextDirection};
use crypto_domain::symbol::Side;

/// The `EVENT_IMPACT` stance of a `VALID` classification for a card of `side` (module doc); `None`
/// when the classification names no catalyst or no side.
pub fn evaluate_event_impact_stance(
    classification: &EventClassificationV1,
    side: Side,
) -> Option<EvidenceStance> {
    if classification.magnitude == 0 {
        return None;
    }
    match (classification.direction, side) {
        (TextDirection::Positive, Side::Long) | (TextDirection::Negative, Side::Short) => {
            Some(EvidenceStance::Supporting)
        }
        (TextDirection::Positive, Side::Short) | (TextDirection::Negative, Side::Long) => {
            Some(EvidenceStance::Conflicting)
        }
        (TextDirection::Mixed | TextDirection::Unclear, _) => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crypto_domain::num::{E8, Rate};
    use crypto_domain::semantic::{
        EventClassificationV1Fields, PolicyTone, TextEventKind, TextHorizon, TextRisk,
    };

    fn classification(direction: TextDirection, magnitude: u8) -> EventClassificationV1 {
        EventClassificationV1Fields {
            evidence_quotes: Vec::new(),
            reasoning: String::new(),
            event_kind: TextEventKind::Regulatory,
            direction,
            magnitude,
            risk: TextRisk::Medium,
            horizon: TextHorizon::Days,
            affected: vec!["BTC".to_string()],
            confidence: Rate(9 * E8 / 10),
            policy_tone: PolicyTone::NotStated,
        }
        .try_into()
        .expect("valid fixture")
    }

    #[test]
    fn no_catalyst_gives_no_item() {
        let event = classification(TextDirection::Positive, 0);
        assert_eq!(evaluate_event_impact_stance(&event, Side::Long), None);
    }

    #[test]
    fn mixed_and_unclear_give_no_item() {
        for direction in [TextDirection::Mixed, TextDirection::Unclear] {
            let event = classification(direction, 2);
            assert_eq!(evaluate_event_impact_stance(&event, Side::Long), None);
            assert_eq!(evaluate_event_impact_stance(&event, Side::Short), None);
        }
    }

    #[test]
    fn positive_supports_long_and_conflicts_with_short() {
        let event = classification(TextDirection::Positive, 1);
        assert_eq!(
            evaluate_event_impact_stance(&event, Side::Long),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(
            evaluate_event_impact_stance(&event, Side::Short),
            Some(EvidenceStance::Conflicting)
        );
    }

    #[test]
    fn negative_supports_short_and_conflicts_with_long() {
        let event = classification(TextDirection::Negative, 3);
        assert_eq!(
            evaluate_event_impact_stance(&event, Side::Short),
            Some(EvidenceStance::Supporting)
        );
        assert_eq!(
            evaluate_event_impact_stance(&event, Side::Long),
            Some(EvidenceStance::Conflicting)
        );
    }
}
