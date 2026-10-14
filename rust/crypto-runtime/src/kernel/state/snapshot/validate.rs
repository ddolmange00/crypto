//! Local ownership and PIT checks. Authenticity of pins/proofs/cursors is provided by the
//! artifact hash and original ledger, not by accepting a structurally valid replacement.
use super::*;
use crypto_domain::bar::BarRef;
use crypto_domain::level::LevelEvent;
use crypto_domain::num::{Dur, E8};
use crypto_domain::time::Tf;

pub(super) fn snapshot(
    s: &CampaignStateSnapshot,
    at: Ts,
    limits: CampaignSnapshotLimits,
) -> Result<(), CampaignSnapshotError> {
    require(
        limits.max_entries > 0 && limits.max_string_bytes > 0,
        "zero snapshot limits",
    )?;
    require(
        [
            s.planned.len(),
            s.stages_filled.len(),
            s.claims.len(),
            s.margin_sources
                .as_ref()
                .map_or(0, |book| book.sources.len()),
            s.margin_sources
                .as_ref()
                .map_or(0, |book| book.execution_terms.len()),
            s.stop_lines.len(),
            s.pin.recipe_versions.len(),
        ]
        .into_iter()
        .all(|n| n <= limits.max_entries)
            && s.pin.policy_version.len() <= limits.max_string_bytes,
        "campaign allocation bounds",
    )?;
    if let Some(book) = &s.margin_sources {
        require(
            book.source_limit > 0
                && book.sources.len() <= book.source_limit
                && book.execution_terms.len() <= book.sources.len()
                && book
                    .execution_terms
                    .values()
                    .all(|terms| terms.certified_at <= at),
            "margin source allocation bounds",
        )?;
    }
    require(
        s.stages_filled.windows(2).all(|w| w[0] < w[1]),
        "duplicate/unordered filled stages",
    )?;
    require(
        s.budget.campaign_id == s.campaign_id
            && s.ledger.campaign_id == s.campaign_id
            && s.budget.r0_plan == s.r0_plan
            && s.ledger.side == s.side,
        "financial owner differs",
    )?;
    require(
        s.ledger.layers.iter().all(|l| l.last_filled_at <= at)
            && s.ledger.funding.iter().all(|f| f.at <= at)
            && s.ledger.funding_corrections.iter().all(|f| f.at <= at)
            && s.ledger.funding_current.iter().all(|(_, f)| f.at <= at),
        "future accounting state",
    )?;
    let history = &s.ledger.inventory_history;
    require(
        history.floor.is_none_or(|floor| floor <= at)
            && history
                .economic
                .iter()
                .chain(&history.surviving)
                .all(|(time, _)| *time <= at)
            && history
                .cohorts
                .iter()
                .all(|(_, points)| points.iter().all(|(time, _)| *time <= at)),
        "future economic inventory/cohort",
    )?;
    // next=0 is the existing protection-only orphan sentinel. It must retain the ended build
    // with no active reservation; normal owners must never reuse an original reservation id.
    require(
        if s.next_reservation == 0 {
            s.budget.build_ended && s.budget.open.is_empty()
        } else {
            s.budget
                .used_reservations
                .iter()
                .all(|(id, _)| id.0 < s.next_reservation)
        },
        "reservation cursor could reuse an original grant",
    )?;
    require(
        s.runner_fraction.iter().all(|r| (0..=E8).contains(&r.0)),
        "runner fraction outside [0,1]",
    )?;
    require(
        s.claims.iter().all(|c| {
            c.margin.0 >= 0
                && c.expected_fees.0 >= 0
                && c.margin.checked_add(c.expected_fees).is_ok()
        }),
        "invalid margin claim",
    )?;
    Ok(())
}

pub(super) fn campaign(c: &CampaignState, at: Ts) -> Result<(), CampaignSnapshotError> {
    if c.margin_sources.is_some() {
        crate::kernel::commitment::validate_sources(c).map_err(invalid)?;
        match crate::kernel::commitment::project(c) {
            Ok(claims) => require(
                claims == c.claims,
                "current margin book differs from native ownership",
            )?,
            Err(crate::kernel::commitment::MarginRefusal::LayerGrantConflict) => {
                // The native state retains ambiguous debt and denies increase; it is not
                // interpreted as a successful assignment of leverage across mixed grants.
                let actual = c
                    .claims
                    .iter()
                    .try_fold(Money(0), |n, claim| n.checked_add(claim.total()?))
                    .map_err(invalid)?;
                if let Some(protection) = c.protection
                    && let Some(bound) = c
                        .ledger
                        .calculate_margin_claim(1, protection.realtime_stop.px)
                        .map_err(invalid)?
                {
                    require(
                        actual >= bound.total().map_err(invalid)?,
                        "ambiguous margin debt understated",
                    )?;
                }
            }
            Err(error) => return Err(invalid(format!("margin ownership: {error:?}"))),
        }
    }
    require(
        c.card_id == c.card.card_id
            && c.card_id == c.pin.card_id
            && c.symbol == c.card.symbol
            && c.side == c.card.side
            && c.stf == c.card.scenario_tf
            && c.entry_view == c.card.view_id
            && c.alignment == c.card.alignment
            && c.rank == c.card.rank,
        "entry card identity differs",
    )?;
    require(
        c.pin.card_revision == c.card.revision
            && c.pin.map_revision == c.card.pin.map_revision
            && c.pin.config_hash == c.card.pin.config_hash
            && c.pin.package == c.card.pin.package
            && c.pin.recipe_versions == c.card.pin.recipe_versions
            && c.current_management_scenario_revision >= c.pin.card_revision,
        "entry pin/revision differs",
    )?;
    require(
        c.card.revised_at <= at && c.opened_at.is_none_or(|t| t <= at),
        "future card/open instant",
    )?;
    require(
        c.planned == c.card.stages && c.stages_filled.iter().all(|s| c.planned.contains(s)),
        "entry plan differs",
    )?;
    require(
        c.pin.entry_recipe.as_ref().is_none_or(|recipe| {
            c.pin.recipe_versions.contains(recipe)
                && c.card.allowed_recipes.contains(&recipe.recipe_id)
        }),
        "entry recipe differs from its pinned allowed versions",
    )?;
    require(
        c.card.pinned_geometry.is_none_or(|geometry| {
            EpisodeGeomSnapshot::capture(&geometry) == EpisodeGeomSnapshot::capture(&c.geometry)
        }),
        "entry card geometry differs from campaign",
    )?;
    require(
        c.step_facts.tactical_filled.0 >= 0,
        "negative tactical fill",
    )?;
    // A terminal/held native fill acquires protection without emitting CampaignOpened.
    // Preserve that distinction; the decision owner also verifies its takeover record.
    if let Some(p) = c.protection {
        require(
            p.campaign_id == c.campaign_id && p.side == c.side,
            "protection owner differs",
        )?;
    } else {
        require(
            c.ledger.open_qty().0 == 0 && c.stop_lines.is_empty() && c.pending_stop.is_none(),
            "inventory/history missing protection",
        )?;
    }
    if let Some(target) = c.target {
        require(
            target.zone.lo <= target.zone.hi && target.eps.0 > 0,
            "invalid management target",
        )?;
    }
    // L-3: a BLUE_SKY target replaces the pinned view; both at once would read two T's.
    require(
        c.target.is_none() || c.mgmt.blue_sky.is_none(),
        "management target is a view pin or a BLUE_SKY target, not both",
    )?;
    if let Some(pending) = c.pending_stop {
        // Historical residual re-arm can advance the current stop version after an earlier
        // ratchet. A stale expected version remains data and is refused by the normal CAS.
        require(
            c.protection.is_some()
                && pending.px.0 > 0
                && pending.effective_from > at
                && pending.effective_from <= at.checked_add(Dur::MINUTE).map_err(invalid)?
                && Tf::M1
                    .is_bar_open(pending.effective_from)
                    .map_err(invalid)?,
            "invalid pending stop time/line",
        )?;
    }
    if let Some(t) = &c.thesis {
        require(
            t.campaign_id == c.campaign_id
                && t.card_kind == c.card.kind
                && t.pinned_episode.stf == c.stf
                && t.track.state.stf == c.stf
                && t.pinned_episode.view_id == t.track.state.view_id
                && c.opened_at.is_some(),
            "thesis owner differs",
        )?;
        if let Some(event) = &t.last_event {
            validate_event(c, event, at)?;
            require(
                event.track_id == t.track.state.track_id
                    && event.view_id == t.pinned_episode.view_id,
                "last thesis event belongs to another track",
            )?;
        }
        require(
            t.track.state.geom.is_none_or(|g| {
                EpisodeGeomSnapshot::capture(&g) == EpisodeGeomSnapshot::capture(&t.geom)
            }),
            "pinned thesis geometry drift",
        )?;
    }
    management(c, at)
}

fn bar(c: &CampaignState, b: &BarRef, at: Ts) -> Result<(), CampaignSnapshotError> {
    require(
        b.symbol == c.symbol && b.close_time <= at,
        "foreign/future management bar",
    )
}

fn validate_event(c: &CampaignState, e: &LevelEvent, at: Ts) -> Result<(), CampaignSnapshotError> {
    bar(c, &e.bar_ref, at)?;
    require(
        e.stf == c.stf && e.available_at >= e.bar_ref.close_time && e.available_at <= at,
        "management event timeframe/availability",
    )
}

fn management(c: &CampaignState, at: Ts) -> Result<(), CampaignSnapshotError> {
    let m = &c.mgmt;
    require(
        [m.last_proof_at, m.htf_flip_seen]
            .into_iter()
            .flatten()
            .all(|t| t <= at),
        "future management cursor",
    )?;
    require(
        m.promotions.iter().all(|p| {
            p.at <= at
                && p.from_revision < p.to_revision
                && p.to_revision <= c.current_management_scenario_revision
        }) && m
            .promotions
            .windows(2)
            .all(|w| w[0].at <= w[1].at && w[0].to_revision <= w[1].from_revision),
        "invalid promotion history",
    )?;
    if let Some(p) = &m.package_stf_proof {
        bar(c, &p.bar, at)?;
        require(
            p.bar.tf == c.stf && p.new_trail_swing.is_none_or(|v| v.0 > 0),
            "invalid STF swing proof",
        )?;
        if let Some(pullback) = &p.pullback {
            bar(c, &pullback.pullback, p.bar.close_time)?;
            bar(c, &pullback.internal, p.bar.close_time)?;
            require(
                pullback.pullback.tf == c.stf
                    && pullback.internal.tf == c.stf
                    && pullback.internal_px.0 > 0
                    && pullback.close.0 > 0,
                "invalid pullback proof",
            )?;
        }
    }
    for event in [m.package_close_break, m.package_pinned_touch]
        .into_iter()
        .flatten()
    {
        validate_event(c, &event, at)?;
    }
    if let Some(death) = m.package_thesis_death {
        validate_event(c, &death.event, at)?;
        require(
            death.signal.campaign_id == c.campaign_id
                && death.signal.level_event == death.event.idempotency_key()
                && death.signal.kind == crypto_domain::trigger::ThesisSignalKind::PairFired
                && death.death.is_some(),
            "thesis death signal differs from event",
        )?;
    }
    if let Some(proof) = m.package_break_void {
        validate_event(c, &proof.event, at)?;
        if let Some(prior) = proof.close_break {
            validate_event(c, &prior, at)?;
        }
    }
    if let Some(proof) = m.package_target {
        require(
            proof.zone.lo <= proof.zone.hi && proof.observed_at.is_none_or(|t| t <= at),
            "target proof geometry/time",
        )?;
        for event in [
            proof.close_break,
            proof.accepted,
            proof.event.map(|p| p.event),
            proof.event.and_then(|p| p.predecessor),
        ]
        .into_iter()
        .flatten()
        {
            validate_event(c, &event, at)?;
            require(
                event.track_id == proof.track_id && event.view_id == proof.view_id,
                "target event owner differs",
            )?;
        }
    }
    if let Some((layer, zone)) = m.pyramid_retest {
        require(
            (1..=2).contains(&layer) && zone.lo <= zone.hi,
            "invalid pyramid retest",
        )?;
    }
    Ok(())
}
