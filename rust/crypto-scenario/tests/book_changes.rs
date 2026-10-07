//! Real ScenarioBook cards/fill facts -> single-writer management changes and refusal atomicity.
mod book_fixture;
use book_fixture::*;
use crypto_domain::campaign::{
    BuildPhase, Campaign, CampaignFields, CampaignLifecycle, CampaignPin, Layer, LayerFields,
    LayerKind,
};
use crypto_domain::ids::{CampaignId, Digest32, LayerId, Revision};
use crypto_domain::level::{LevelEventKind, LsmRow};
use crypto_domain::num::{E8, Money, Qty};
use crypto_domain::scenario::{
    ChangeAction, EntryStage, PolicyDelta, RevisionCause, ScenarioChangeRequest,
    ScenarioRevisionKind,
};
use crypto_domain::shadow::{
    MarkSource, ProtectionState, ProtectionStateFields, ProtectionStatus, StopLine,
};
use crypto_domain::time::Tf;
use crypto_domain::trend::Alignment;
use crypto_scenario::book::{
    FillFact, RevisionRecord, ScenarioBook, StepInput, StfStep, SymbolStep,
};

fn campaign_for(card: &crypto_domain::scenario::ScenarioCard) -> Fallible<Campaign> {
    let id = CampaignId(card.card_id.0);
    let layer = Layer::try_from(LayerFields {
        layer_id: LayerId(1),
        kind: LayerKind::Build(EntryStage::Scout),
        qty: Qty(E8),
        avg_px: px(1100),
        u_px: px(1),
        filled_at: hour(1),
    })?;
    Ok(Campaign::try_from(CampaignFields {
        campaign_id: id,
        symbol: card.symbol,
        side: card.side,
        lifecycle: CampaignLifecycle::Open,
        entry_card_pin: CampaignPin {
            package: card.pin.package.clone(),
            entry_recipe: None,
            card_id: card.card_id,
            card_revision: card.revision,
            map_revision: card.pin.map_revision,
            recipe_versions: card.pin.recipe_versions.clone(),
            policy_version: "v3_initial".into(),
            config_hash: card.pin.config_hash,
            release_bundle_id: Digest32([0; 32]),
        },
        current_management_scenario_revision: card.revision,
        r0_plan: Money(10_000 * i128::from(E8).pow(2)),
        r_filled: layer.risk(),
        build_state: BuildPhase::ScoutOnly,
        layers: vec![layer],
        realized: Money(12),
        unrealized: Money(30),
        cost_budget: Money(100),
        cost_spent: Money(1),
        protection: ProtectionState::try_from(ProtectionStateFields {
            campaign_id: id,
            side: card.side,
            close_stop: Some(StopLine {
                px: card.thesis_px,
                version: 1,
            }),
            realtime_stop: StopLine {
                px: card.emergency_px,
                version: 1,
            },
            reduce_only: true,
            status: ProtectionStatus::Protected,
            mark_source: MarkSource::Last1m,
        })?,
        promotion_history: vec![],
        htf_reversal_latch: false,
    })?)
}

fn fixture() -> Fallible<(ScenarioBook, SymbolData, Campaign, ScenarioChangeRequest)> {
    let mut book = ScenarioBook::create();
    let original = btc_1h(vec![approaching()], vec![approach(hour(1))?], hour(1))?;
    let out = run_step(&mut book, hour(1), &original, &Extras::default())?;
    let card = card_of(&out, crypto_domain::scenario::CardKind::SB)?;
    let campaign = campaign_for(&card)?;
    let accept = event(
        LevelEventKind::Accept,
        LsmRow::L10,
        on(crypto_domain::ids::LevelTrackId(200), vid(R), Tf::H1),
        1,
        Some(TOUCH_A),
        hour(2),
    )?;
    let stf = StfData::new(
        view_set_on(
            Tf::H1,
            hour(2),
            vec![
                view(D, 700, 750)?,
                view(S, 1000, 1050)?,
                view(R, 1400, 1450)?,
                view(40, 1800, 1850)?,
                view(50, 2100, 2150)?,
            ],
        )?,
        vec![approaching()],
        vec![accept],
    );
    let symbol = SymbolData::btc(vec![stf]);
    run_step(
        &mut book,
        hour(2),
        std::slice::from_ref(&symbol),
        &Extras {
            fills: vec![FillFact {
                card_id: card.card_id,
                stage: EntryStage::Scout,
                at: hour(2),
            }],
            ..Default::default()
        },
    )?;
    let request = ScenarioChangeRequest {
        campaign_id: campaign.campaign_id,
        entry_card_pin: campaign.entry_card_pin.clone(),
        current_revision: campaign.current_management_scenario_revision,
        action: ChangeAction::Promote,
        cause: RevisionCause::LevelEvent(accept.idempotency_key()),
        requested_policy_delta: PolicyDelta {
            runner_alignment: Some(Alignment::With),
            pyramid_allowed: Some(true),
            target_view: Some(vid(40)),
            close_stop_floor: Some(px(1375)),
        },
    };
    Ok((book, symbol, campaign, request))
}

fn apply(
    book: &mut ScenarioBook,
    symbol: &SymbolData,
    campaign: &Campaign,
    request: &ScenarioChangeRequest,
) -> Result<RevisionRecord, crypto_scenario::book::BookError> {
    let s = &symbol.stfs[0];
    let stfs = [StfStep {
        views: &s.views,
        trend: s.trend,
        lsm_states: &s.states,
        events: &s.events,
        last_px: s.last_px,
        origins: &s.origins,
        leg: s.leg,
        sweeps: &s.sweeps,
        gapped: s.gapped,
        late: false,
    }];
    let symbols = [SymbolStep {
        symbol: symbol.symbol,
        tick: tick(),
        capabilities: symbol.caps.clone(),
        costs: symbol.costs,
        stfs: &stfs,
        trends: &symbol.trends,
    }];
    book.apply_change_request(
        &StepInput {
            decision_at: hour(2),
            map_revision: Revision(1),
            config_hash: Digest32([3; 32]),
            symbols: &symbols,
            campaigns: &[],
            fills: &[],
            btc: &[],
            macro_windows: &[],
            packages: &FixturePackages,
        },
        campaign,
        request,
        &policy(),
        &lsm_policy(),
    )
}

#[test]
fn management_request_revises_real_card_and_coherent_gate_without_rewriting_entry_geometry()
-> TestResult {
    for promote in [true, false] {
        let (mut book, symbol, campaign, mut request) = fixture()?;
        if !promote {
            request.action = ChangeAction::Replan;
            request.requested_policy_delta.runner_alignment = None;
            request.requested_policy_delta.pyramid_allowed = None;
            request.requested_policy_delta.close_stop_floor = None;
        }
        let before = book
            .read_card(request.entry_card_pin.card_id)?
            .ok_or("card")?
            .card
            .clone();
        let record = apply(&mut book, &symbol, &campaign, &request)?;
        let snapshot = book.capture_snapshot(hour(2))?;
        book = ScenarioBook::restore_snapshot_checked(
            serde_json::from_slice(&serde_json::to_vec(&snapshot)?)?,
            hour(2),
            crypto_domain::snapshot::SnapshotLimits {
                max_entries: 4096,
                max_string_bytes: 65536,
            },
        )?;
        assert_eq!(book.capture_snapshot(hour(2))?, snapshot);
        assert_eq!(record.revision.from, before.revision);
        assert_eq!(record.revision.to, Revision(before.revision.0 + 1));
        assert_eq!(
            record.revision.kind,
            if promote {
                ScenarioRevisionKind::Promoted
            } else {
                ScenarioRevisionKind::Revised
            }
        );
        assert_eq!(
            record.revision.cause,
            RevisionCause::ChangeRequest {
                campaign_id: campaign.campaign_id,
                current_revision: request.current_revision
            }
        );
        assert_eq!(record.card.targets.t1_near, px(1800));
        assert_eq!(record.card.pin, before.pin);
        assert_eq!(
            (
                record.card.thesis_px,
                record.card.emergency_px,
                record.card.anchor_zone
            ),
            (before.thesis_px, before.emergency_px, before.anchor_zone)
        );
        let after = book.read_card(before.card_id)?.ok_or("card")?;
        assert_eq!(after.gate.t1_near, record.card.targets.t1_near);
        assert_eq!(
            after.gate.reading.net_room_r.unwrap_or_default(),
            record.card.net_room_r
        );
        assert_eq!(
            after.target_plan.runner_fraction,
            policy().runner_fraction.read(if promote {
                Alignment::With
            } else {
                Alignment::Neutral
            })
        );
        assert!(
            apply(&mut book, &symbol, &campaign, &request).is_err(),
            "duplicate never writes again"
        );
        assert_eq!(
            book.read_card(before.card_id)?.ok_or("card")?.card.revision,
            record.revision.to
        );
    }
    Ok(())
}

#[test]
fn stale_foreign_future_skipped_target_and_invalid_delta_leave_book_unchanged() -> TestResult {
    for case in 0..8 {
        let (mut book, mut symbol, campaign, mut request) = fixture()?;
        match case {
            0 => request.current_revision = Revision(0),
            1 => request.campaign_id = CampaignId(999),
            2 => request.entry_card_pin.config_hash = Digest32([9; 32]),
            3 => {
                symbol.stfs[0].events[0] = crypto_domain::level::LevelEvent::try_from(
                    crypto_domain::level::LevelEventFields {
                        available_at: hour(3),
                        ..symbol.stfs[0].events[0].into_fields()
                    },
                )?
            }
            4 => request.requested_policy_delta.target_view = Some(vid(50)),
            5 => request.requested_policy_delta.close_stop_floor = Some(px(1300)),
            6 => {
                request.action = ChangeAction::Replan;
            }
            _ => symbol.stfs[0].views.views[3].anchor_member.available_at = hour(3),
        }
        let before = format!("{book:?}");
        assert!(
            apply(&mut book, &symbol, &campaign, &request).is_err(),
            "case {case}"
        );
        assert_eq!(format!("{book:?}"), before, "refusal case {case} is atomic");
    }
    Ok(())
}
