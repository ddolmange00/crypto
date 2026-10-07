use super::*;
use crate::bundle::program::AtomReference;
use crate::cards::StageAnchor;
use crypto_domain::level::is_scenario_tf;
use crypto_domain::num::{E8, Rate};

fn event(key: &LevelEventKey, at: Ts) -> Result<(), BookError> {
    require(
        is_scenario_tf(key.stf) && key.bar_close_time <= at,
        "future/foreign scenario event",
    )
}

pub(super) fn card(e: &BookCard, at: Ts, limits: SnapshotLimits) -> Result<(), BookError> {
    let c = &e.card;
    require(
        e.is_open() && c.revised_at <= at && e.management_changed_at.is_none_or(|t| t <= at),
        "terminal/future book card",
    )?;
    event(&e.created_by, c.created_at)?;
    require(
        e.created_by.track_id == c.track_id
            && e.created_by.stf == c.scenario_tf
            && crate::pairing::compute_card_id(
                c.symbol,
                c.scenario_tf,
                c.track_id,
                c.kind,
                e.consume,
            )? == c.card_id,
        "card creation/consume identity differs",
    )?;
    if let Some(trigger) = &e.triggered_by {
        event(trigger, at)?;
        require(
            trigger.track_id == c.track_id && trigger.stf == c.scenario_tf,
            "card trigger owner differs",
        )?;
    }
    require(
        e.anchor.lo == c.anchor_zone.lo
            && e.anchor.hi == c.anchor_zone.hi
            && e.anchor.lo.0 > 0
            && e.anchor.lo <= e.anchor.hi
            && e.anchor.eps.0 > 0
            && e.anchor.a.is_finite()
            && e.anchor.a > 0.0,
        "invalid card anchor geometry",
    )?;
    let g = e.gate;
    require(
        g.thesis_px == c.thesis_px
            && g.emergency_px == c.emergency_px
            && g.t1_near == c.targets.t1_near
            && g.reference_px == g.reading.entry
            && g.emergency_px == g.reading.emergency
            && g.t1_near == g.reading.t1_near
            && g.reference_px.0 > 0
            && g.order_limit.0 > 0
            && g.reading.cost.0 >= 0,
        "card gate owner/price differs",
    )?;
    let net = if g.reading.u.0 > 0 {
        let value = g
            .reading
            .target
            .0
            .checked_sub(g.reading.cost.0)
            .and_then(|n| n.checked_mul(i128::from(E8)))
            .ok_or(input_error("gate snapshot arithmetic overflow"))?
            .div_euclid(g.reading.u.0);
        Some(Rate(
            i64::try_from(value).map_err(|_| input_error("gate snapshot rate overflow"))?,
        ))
    } else {
        None
    };
    require(
        net == g.reading.net_room_r && net.unwrap_or_default() == c.net_room_r,
        "card room reading differs",
    )?;
    require(
        e.stage_plan.iter().map(|p| p.stage).collect::<Vec<_>>() == c.stages
            && e.filled.iter().all(|s| c.stages.contains(s)),
        "card stage plan differs",
    )?;
    for stage in &e.stage_plan {
        require(
            match stage.anchor {
                StageAnchor::EntryBand { cap } => cap.0 > 0,
                StageAnchor::BuildZone { band } => band.lo.0 > 0 && band.lo <= band.hi,
            },
            "invalid stage anchor",
        )?;
    }
    let p = e.target_plan;
    require(
        (0..=E8).contains(&p.t1_fraction.0)
            && (0..=E8).contains(&p.runner_fraction.0)
            && p.t1_fraction.0 + p.runner_fraction.0 == E8
            && p.size_mult.0 >= 0,
        "invalid target split/size",
    )?;
    if let Some(r) = &e.package_review {
        require(
            r.schema == "crypto.v3.package_review.v1"
                && r.at <= at
                && r.card_id == c.card_id
                && r.card_revision <= c.revision
                && r.symbol == c.symbol
                && r.stf == c.scenario_tf
                && r.track_id == c.track_id
                && c.pin.package.as_deref() == Some(r.package.as_ref())
                && r.assessment.invalidate.atoms.len() <= limits.max_entries,
            "package review owner/time/allocation differs",
        )?;
        // A management revision can make this assessment stale. Preserve it, do not grant
        // entry or recompute its historical truth from current observations.
        // Room is re-checked per stage at its actual limit (v57), so it is not part of the grant.
        require(
            !r.entry_allowed
                || (!r.invalidation_latched
                    && r.assessment.invalidate.truth == crate::bundle::program::Truth::False),
            "package review permission contradicts its assessment",
        )?;
        let atoms = &r.assessment.invalidate.atoms;
        require(
            atoms
                .windows(2)
                .all(|w| w[0].instruction < w[1].instruction)
                && atoms.iter().all(|a| {
                    a.reading.assess_at(r.at) == a.reading
                        && match &a.reference {
                            AtomReference::Condition(c) => {
                                c.recipe_id.len() <= limits.max_string_bytes
                                    && c.condition_id.len() <= limits.max_string_bytes
                            }
                            AtomReference::Fact(_) => true,
                        }
                }),
            "package review atom time/order/text bound differs",
        )?;
    }
    Ok(())
}

pub(super) fn book(b: &ScenarioBook, at: Ts) -> Result<(), BookError> {
    let at = match b.last_step {
        Some(last) => last,
        None => {
            require(
                b.cards.is_empty()
                    && b.consumed.is_empty()
                    && b.last_created.is_empty()
                    && b.firings.is_empty()
                    && b.seen.is_empty(),
                "unstepped book contains history",
            )?;
            at
        }
    };
    for e in b.cards.values() {
        require(e.pair != Some(e.card.card_id), "card pairs with itself")?;
        if let Some(peer) = e.pair.and_then(|id| b.cards.get(&id)) {
            require(
                peer.pair == Some(e.card.card_id)
                    && peer.card.track_id == e.card.track_id
                    && peer.consume == e.consume
                    && peer.card.symbol == e.card.symbol
                    && peer.card.scenario_tf == e.card.scenario_tf,
                "retained card pair differs",
            )?;
        }
    }
    for keys in b.consumed.values() {
        require(
            !keys.is_empty()
                && keys.iter().all(|(key, t)| {
                    *t <= at
                        && match key {
                            ConsumeKey::Approach { bar_close, .. } => *bar_close <= *t,
                            ConsumeKey::Touch(_) => true,
                        }
                }),
            "invalid consumed creation time",
        )?;
    }
    require(
        b.last_created.values().all(|t| *t <= at),
        "future last creation",
    )?;
    let mut firings = BTreeSet::new();
    require(
        b.firings
            .iter()
            .all(|f| f.available_at <= at && is_scenario_tf(f.stf) && firings.insert(*f)),
        "duplicate/future branch firing",
    )?;
    for key in &b.seen {
        event(key, at)?;
    }
    Ok(())
}
