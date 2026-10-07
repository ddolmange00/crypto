//! Retained original entry card and its evidence, without current-book substitution.
//! Borrow the durable first-reservation card, never substitute the book's current context.
use super::*;
use crypto_domain::scenario::SecondTarget;
use crypto_scenario::ttl::compute_ttl_deadline;

pub(super) fn append_rows(
    rows: &mut Rows,
    campaign: &super::super::state::CampaignState,
    ledger_ref: &str,
) -> Result<(), ReadModelError> {
    let card = &campaign.card;
    let ttl_deadline =
        compute_ttl_deadline(card.scenario_tf, card.created_at, card.ttl_bars).map_err(refuse)?;
    let campaign_id = campaign.campaign_id.to_string();
    let card_id = campaign.card_id.to_string();
    let prefix = format!("campaign:{campaign_id}:entry");
    let symbol = format!("{:?}", campaign.symbol);
    let source = format!(
        "{ledger_ref}/retained-entry-card:{card_id}:{}",
        card.revision.0
    );
    let (t2, t2_kind) = match card.targets.t2 {
        SecondTarget::View { near, .. } => (near, "VIEW"),
        SecondTarget::BlueSky { virtual_px } => (virtual_px, "BLUE_SKY"),
    };
    let mut row = object(json!({
        "key":prefix, "kind":"ENTRY_PLAN", "plan_scope":"PINNED_ENTRY_CARD",
        "campaign_id":campaign_id, "card_id":card_id, "symbol":symbol,
        "side":format!("{:?}",card.side), "tf":format!("{:?}",card.scenario_tf),
        "variant":format!("{:?}",card.variant), "status":"RETAINED_ENTRY_CARD",
        "card_revision":card.revision.0, "source_ref":source,
        "lo_e8":card.anchor_zone.lo.0.to_string(), "hi_e8":card.anchor_zone.hi.0.to_string(),
        "thesis_e8":card.thesis_px.0.to_string(), "emergency_e8":card.emergency_px.0.to_string(),
        "t1_e8":card.targets.t1_near.0.to_string(), "t2_e8":t2.0.to_string(), "t2_kind":t2_kind,
        "net_room_e8":card.net_room_r.0.to_string(), "ttl_bars":u64::from(card.ttl_bars),
        "ttl_deadline_us":ttl_deadline.0,
        "created_at_us":card.created_at.0, "revised_at_us":card.revised_at.0,
        "alignment":format!("{:?}",card.alignment), "rank":format!("{:?}",card.rank),
        "reason":"ORIGINAL_BOOK_CONTEXT_NOT_RETAINED_IN_CAMPAIGN_OWNER:STAGE_ANCHORS,GATE_COST,TRIGGER_EVENT,REVIEW_ATOMS",
    }))?;
    package_columns(&mut row, campaign.pin.package.as_deref());
    append(rows, "cardbook", Value::Object(row))?;
    for (ordinal, stage) in card.stages.iter().enumerate() {
        append(
            rows,
            "cardbook",
            json!({
                "key":format!("{prefix}:stage:{ordinal}"), "kind":"ENTRY_STAGE",
                "plan_scope":"PINNED_ENTRY_CARD", "campaign_id":campaign_id,
                "card_id":card_id, "symbol":symbol, "ordinal":ordinal as u64,
                "stage":format!("{stage:?}"), "source_ref":source,
                "reason":"ORIGINAL_STAGE_ANCHOR_NOT_RETAINED_IN_CAMPAIGN_OWNER",
            }),
        )?;
    }
    // These are the original card's recorded context items, not its unretained rule atoms.
    for (ordinal, item) in card
        .supporting_evidence
        .iter()
        .chain(&card.conflicting_evidence)
        .enumerate()
    {
        append(
            rows,
            "whynot",
            json!({
                "key":format!("{prefix}:evidence:{ordinal}"), "kind":"ENTRY_EVIDENCE",
                "plan_scope":"PINNED_ENTRY_CARD", "campaign_id":campaign_id,
                "card_id":card_id, "symbol":symbol, "ordinal":ordinal as u64,
                "reference":format!("{:?}",item.source), "stance":format!("{:?}",item.stance),
                "provenance":format!("{:?}",item.provenance), "available_at_us":item.available_at.0,
                "at_us":card.revised_at.0, "source_ref":source,
            }),
        )?;
    }
    Ok(())
}
