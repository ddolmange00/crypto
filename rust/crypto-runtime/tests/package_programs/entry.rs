//! Pinned actual common trigger -> typed evaluation receipt -> isolated production ledger writer.
//! This is not a full warm-history Kernel entry/fill/manage test.
use super::super::{Fallible, kernel_fixture, registry, trigger_fixture};
use crypto_domain::ids::{Digest32, RecipeId, Revision};
use crypto_domain::level::{LevelEvent, LevelEventKind, LsmRow};
use crypto_domain::scenario::{CardKind, CardVariant};
use crypto_domain::symbol::Symbol;
use crypto_domain::time::Tf;
use crypto_domain::transition::DurableTransitionKind as K;
use crypto_scenario::bundle::candidates::{CandidateRequest, evaluate_candidates};
use crypto_scenario::bundle::conditions::EntryConditionFrame;
use crypto_scenario::bundle::entry::{
    PackageCandidateRejection, PackageEntryRecord, evaluate_entry_program,
};
use crypto_scenario::bundle::program::{AtomReading, FactIssue};
use crypto_scenario::trigger::TriggerLedger;
use crypto_store::ledger::{LedgerPolicy, LedgerReader, TransitionRecord, Watermark};
use std::collections::BTreeMap;

#[test]
fn pinned_stage_receipt_roundtrips_with_technical_readiness_and_missing_feed_refusal()
-> Fallible<()> {
    let registry = registry(Some("REFERENCE_A"), Digest32([3; 32]))?;
    let pin = registry
        .select_pins(
            Symbol::BTC,
            Tf::H1,
            CardVariant::SbR,
            CardKind::SB,
            &BTreeMap::new(),
        )?
        .pop()
        .ok_or("pin")?;
    let body = registry.fetch_pinned(&pin)?;
    let mut ctx = trigger_fixture::card(CardVariant::SbR)?;
    ctx.recipe_id = RecipeId("A".into());
    ctx.package = Some(Box::new(pin.clone()));
    let hit = trigger_fixture::sb_scout_hit(&ctx)?;
    let mut touch = trigger_fixture::level_event(LevelEventKind::LevelHeld, 0)?.into_fields();
    touch.kind = LevelEventKind::Touch;
    touch.lsm_row = LsmRow::L02;
    touch.held_shape = None;
    touch.bar_ref = crypto_domain::bar::BarRef::try_from(crypto_domain::bar::BarRefFields {
        symbol: ctx.symbol,
        tf: Tf::M1,
        open_time: trigger_fixture::at(60),
        close_time: trigger_fixture::at(61),
    })?;
    touch.available_at = trigger_fixture::at(61);
    // L02 from IDLE emits both LEVEL_APPROACH and TOUCH at the same availability instant.
    let mut approach = touch;
    approach.kind = LevelEventKind::LevelApproach;
    let history = [
        LevelEvent::try_from(approach)?,
        LevelEvent::try_from(touch)?,
    ];
    let ledger = TriggerLedger::default();
    let evaluation = evaluate_entry_program(
        body.ir(),
        &EntryConditionFrame {
            card: &ctx,
            card_created_at: trigger_fixture::at(0),
            hit: &hit,
            level_events: &history,
            triggered_by: None,
            decision_at: trigger_fixture::at(70),
            ledger: &ledger,
        },
        |fact| match fact {
            crypto_scenario::bundle::expression::Fact::Always(value) => {
                AtomReading::known(*value, trigger_fixture::at(70))
            }
            _ => AtomReading::unknown(FactIssue::Missing),
        },
    )?;
    assert!(evaluation.eligible);
    verify_creation_window(body.ir(), &ctx, &hit, &history, &ledger)?;
    assert_eq!(ledger, TriggerLedger::default());
    let record = PackageEntryRecord {
        schema: "crypto.v3.package_entry.v1".into(),
        at: trigger_fixture::at(70),
        card_id: ctx.card_id,
        card_revision: Revision(1),
        package: Box::new(pin.clone()),
        recipe: ctx.recipe_id.clone(),
        stage: hit.stage,
        trigger: hit.event.clone(),
        evaluation,
        execution_ready: registry.require_entry_programs(&pin).is_ok(),
    };
    assert!(record.execution_ready);
    let readiness = registry.assess_readiness(&pin);
    assert!(
        !readiness.ready(),
        "a stage receipt does not approve risk/capital"
    );
    // An actual missing feed never reaches the program. Its recipe/pin refusal is still durable.
    let versions = [crypto_domain::ids::RecipeVersion {
        recipe_id: ctx.recipe_id.clone(),
        version: body.ir().recipes["A"].package.version.clone(),
    }];
    let missing = trigger_fixture::missing();
    let mut input = trigger_fixture::inputs(
        trigger_fixture::at(70),
        trigger_fixture::feed(missing, missing, missing),
    );
    input.feed.stf = missing;
    let mut assessments = evaluate_candidates(
        body.ir(),
        &CandidateRequest {
            context: &ctx,
            recipes: &versions,
            stage: record.stage,
            card_created_at: trigger_fixture::at(0),
            t1_near: trigger_fixture::p("110"),
            inputs: &input,
            ledger: &ledger,
            rules: &trigger_fixture::policy(),
        },
        |_| AtomReading::unknown(FactIssue::Missing),
    )?;
    let refusal = assessments.pop().ok_or("missing feed refusal")?;
    assert!(refusal.hit.is_none());
    assert!(refusal.evaluation.is_none());
    assert_eq!(refusal.reason.as_deref(), Some("NOT_QUALIFIED:StfGapped"));
    let rejection = PackageCandidateRejection {
        schema: "crypto.v3.package_candidate_rejection.v1".into(),
        at: record.at,
        card_id: record.card_id,
        card_revision: record.card_revision,
        package: Box::new(pin),
        recipe: refusal.recipe,
        stage: record.stage,
        trigger: None,
        reason: refusal.reason.ok_or("reason")?,
    };
    let temp = tempfile::Builder::new()
        .prefix("crypto_i42_entry_receipt_")
        .tempdir()?;
    let path = temp.path().join("ledger.sqlite3");
    let run = crypto_domain::fingerprint::RunKey(Digest32([7; 32]));
    let mut writer = kernel_fixture::open_ledger_writer(&path, run)?;
    writer.append(
        &[
            TransitionRecord::from_payload(K::PackageEvaluated, record.at, &record)?,
            TransitionRecord::from_payload(K::PackageEvaluated, rejection.at, &rejection)?,
        ],
        Watermark::W1,
    )?;
    drop(writer);
    let reader = LedgerReader::open(&path, &LedgerPolicy::default())?;
    let rows = reader.rows_after(0).collect::<Result<Vec<_>, _>>()?;
    assert_eq!(rows.len(), 2);
    assert_eq!(rows[0].kind, K::PackageEvaluated);
    assert_eq!(
        crypto_store::ledger::lane_of(rows[0].kind),
        crypto_store::ledger::LedgerLane::P2
    );
    assert!(rows[0].external_payload().is_none());
    assert_eq!(
        serde_json::from_str::<PackageEntryRecord>(&rows[0].payload)?,
        record
    );
    assert_eq!(
        serde_json::from_str::<PackageCandidateRejection>(&rows[1].payload)?,
        rejection
    );
    assert_eq!(rows[1].kind, K::PackageEvaluated);
    assert!(rows[1].external_payload().is_none());
    let tail = reader.verify()?;
    assert_eq!(tail.chain.head, rows[1].chain_head);
    assert_eq!(tail.chain.last_seq, 2);
    Ok(())
}

fn verify_creation_window(
    ir: &crypto_scenario::bundle::BundleIr,
    ctx: &crypto_scenario::trigger::CardContext,
    hit: &crypto_scenario::trigger::TriggerHit,
    history: &[LevelEvent; 2],
    ledger: &TriggerLedger,
) -> Fallible<()> {
    use crypto_scenario::bundle::entry::evaluate_entry_program_from_creation;
    let exact = history[0].idempotency_key();
    let mut foreign = exact;
    foreign.track_id.0 += 1;
    for (origin, created, foreign_symbol, future, eligible) in [
        (Some(exact), 65, false, false, true),
        (None, 65, false, false, false),
        (Some(foreign), 65, false, false, false),
        (Some(exact), 65, true, false, false),
        (Some(exact), 65, false, true, false),
        (Some(exact), 75, false, false, false),
    ] {
        let mut evidence = *history;
        let mut fields = evidence[0].into_fields();
        if foreign_symbol {
            let mut bar = fields.bar_ref.into_fields();
            bar.symbol = Symbol::BTC;
            assert_ne!(bar.symbol, ctx.symbol);
            fields.bar_ref = crypto_domain::bar::BarRef::try_from(bar)?;
        }
        if future {
            fields.available_at = trigger_fixture::at(80);
        }
        evidence[0] = LevelEvent::try_from(fields)?;
        let result = evaluate_entry_program_from_creation(
            ir,
            &EntryConditionFrame {
                card: ctx,
                card_created_at: trigger_fixture::at(created),
                hit,
                level_events: &evidence,
                triggered_by: None,
                decision_at: trigger_fixture::at(80),
                ledger,
            },
            origin,
            |fact| match fact {
                crypto_scenario::bundle::expression::Fact::Always(value) => {
                    AtomReading::known(*value, trigger_fixture::at(80))
                }
                _ => AtomReading::unknown(FactIssue::Missing),
            },
        )?;
        assert_eq!(
            result.eligible, eligible,
            "origin={origin:?} created={created} foreign_symbol={foreign_symbol} future={future}: {result:?}"
        );
    }
    Ok(())
}
