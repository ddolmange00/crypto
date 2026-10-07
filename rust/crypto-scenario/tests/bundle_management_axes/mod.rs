//! Management axes: missing optional RF, owner corruption, PIT and actual provider constraints.
use super::{Fallible, HOUR, bar, body, frame, pin};
use crypto_domain::campaign::ThesisDeath;
use crypto_domain::ids::{CampaignId, EpisodeId, LevelTrackId};
use crypto_domain::level::{LevelEvent, LevelEventFields, LevelEventKind, LsmRow};
use crypto_domain::num::{Px, Ts};
use crypto_domain::shadow::{MarkSource, StopLine};
use crypto_domain::trigger::{PinnedEpisode, ThesisSignal, ThesisSignalKind};
use crypto_scenario::bundle::management_axes::{ManagementAxis as A, evaluate_management_axes};
use crypto_scenario::bundle::management_axis_conditions::{
    ManagementAxisFrame, ManagementMarkProof, PinnedAxisProof,
};
use crypto_scenario::bundle::program::{AtomReading, FactIssue, Truth};
use crypto_scenario::evidence::{EvidenceProvider, EvidenceVerdict};
use crypto_scenario::recipe::package::Predicate;
use crypto_scenario::thesis::ThesisEmission;

#[test]
fn optional_unknown_is_visible_and_required_unknown_cannot_grant_increases() -> Fallible<()> {
    let bundle = body(|_| {})?;
    let evaluate = |required_missing| {
        evaluate_management_axes(bundle.ir(), &pin(), Ts(4 * HOUR), |_, condition| {
            if matches!(
                condition.condition.predicate,
                Predicate::EvidenceConflict(_)
            ) || required_missing
            {
                AtomReading::unknown(FactIssue::Missing)
            } else {
                AtomReading::known(false, Ts(4 * HOUR))
            }
        })
    };
    let optional = evaluate(false)?;
    assert_eq!(optional.soft.truth, Truth::Unknown);
    assert!(!optional.gates().required_unknown);
    assert!(!optional.gates().add_blocked);
    assert!(evaluate(true)?.gates().required_unknown);
    let mut ir = bundle.ir().clone();
    ir.recipes.get_mut("A").ok_or("recipe")?.axes.add_blockers = vec![u32::MAX];
    assert!(
        evaluate_management_axes(&ir, &pin(), Ts(4 * HOUR), |_, _| AtomReading::known(
            false,
            Ts(4 * HOUR)
        ))
        .is_err()
    );
    let mut wrong = pin();
    wrong.entry_recipe = None;
    assert!(
        evaluate_management_axes(
            bundle.ir(),
            &wrong,
            Ts(4 * HOUR),
            |_, _| AtomReading::known(true, Ts(4 * HOUR))
        )
        .is_err()
    );
    let record_only = evaluate_management_axes(bundle.ir(), &pin(), Ts(4 * HOUR), |_, _| {
        AtomReading::known(true, Ts(5 * HOUR))
    })?;
    assert_eq!(record_only.hard.truth, Truth::Unknown);
    assert!(record_only.gates().required_unknown);
    Ok(())
}

#[test]
fn initial_risk_uses_actual_same_close_proof_without_granting_post_fill_swing_or_hard_truth()
-> Fallible<()> {
    let bundle = body(|_| {})?;
    let find = |id: &str| {
        bundle
            .ir()
            .conditions
            .iter()
            .find(|c| c.condition.id == id)
            .map(|c| &c.condition)
            .ok_or("condition")
    };
    let risk = find("anchor_risk")?;
    let mut f = axis_frame()?;
    f.frame.opened_at = Ts(4 * HOUR);
    let proof = f.thesis.as_mut().ok_or("proof")?;
    proof.risk_active = true;
    proof.close_break = Some(event(4, LevelEventKind::CloseBreak, LsmRow::L05)?);
    for reading in [
        f.read(A::Add, risk),
        f.read(A::Soft, risk),
        f.read_program(risk),
    ] {
        assert_eq!(reading.truth, Truth::True);
        assert_eq!(reading.available_at, Some(Ts(4 * HOUR)));
        assert_eq!(reading.valid_until, Some(Ts(5 * HOUR)));
    }
    assert_eq!(
        f.read(A::Continuation, find("swing_k_trail")?).issue,
        Some(FactIssue::InvalidObservation)
    );
    assert_eq!(
        f.read(A::Hard, find("hard_accept_against")?).truth,
        Truth::Unknown
    );
    let actual = f
        .thesis
        .as_ref()
        .ok_or("proof")?
        .close_break
        .ok_or("break")?;
    for change in [0, 1, 2] {
        let mut fields = actual.into_fields();
        match change {
            0 => fields.episode_id = EpisodeId(99),
            1 => fields.view_id.level_id = crypto_domain::ids::LevelId(99),
            _ => fields.track_id = LevelTrackId(99),
        }
        f.thesis.as_mut().ok_or("proof")?.close_break = Some(LevelEvent::try_from(fields)?);
        assert_eq!(
            f.read(A::Add, risk).issue,
            Some(FactIssue::InvalidObservation)
        );
    }
    f.thesis.as_mut().ok_or("proof")?.close_break = Some(actual);
    f.frame.decision_at = Ts(3 * HOUR);
    assert_eq!(f.read_program(risk).issue, Some(FactIssue::Future));
    f.frame.decision_at = Ts(4 * HOUR);
    f.closed_bar = None;
    assert_eq!(f.read_program(risk).issue, Some(FactIssue::Missing));
    f.closed_bar = Some(bar(4)?);
    f.thesis.as_mut().ok_or("proof")?.close_break = None;
    assert_eq!(f.read_program(risk).issue, Some(FactIssue::Missing));
    f.thesis.as_mut().ok_or("proof")?.close_break = Some(actual);
    f.frame.opened_at = Ts(5 * HOUR);
    assert_eq!(
        f.read_program(risk).issue,
        Some(FactIssue::InvalidObservation)
    );
    Ok(())
}

pub(super) fn axis_frame() -> Fallible<ManagementAxisFrame> {
    let mut frame = frame()?;
    frame.pullback = None;
    let reference = bar(4)?;
    Ok(ManagementAxisFrame {
        frame,
        closed_bar: Some(reference),
        thesis: Some(PinnedAxisProof {
            campaign_id: CampaignId(7),
            card_kind: crypto_domain::scenario::CardKind::SB,
            track_id: LevelTrackId(11),
            pinned_episode: PinnedEpisode {
                view_id: crypto_domain::ids::ViewId {
                    level_id: crypto_domain::ids::LevelId(11),
                    sub_index: 0,
                },
                stf: crypto_domain::time::Tf::H1,
                episode_id: EpisodeId(1),
            },
            risk_active: false,
            observed_at: Some(Ts(4 * HOUR)),
            current_episode: EpisodeId(1),
            touch: None,
            break_void: None,
            close_break: None,
            emissions: vec![],
        }),
        mark: None,
        target: None,
        new_trail_swing: None,
        stf_swing_observed: true,
        providers_at: None,
        providers: vec![],
        context_evidence: None,
    })
}

#[test]
fn selected_context_degradation_uses_its_original_assessment_without_requiring_raw_rf()
-> Fallible<()> {
    use crypto_domain::num::Dur;
    use crypto_scenario::data_axes::{AxisAssessment, AxisUnknownReason};
    use crypto_scenario::evidence::context::PackageEvidenceFrame;
    use crypto_scenario::sentiment_ctx::{SentimentPolicy, SentimentRow, assess_sentiment};
    let bundle = body(|_| {})?;
    let mut condition = bundle
        .ir()
        .conditions
        .iter()
        .find(|c| matches!(c.condition.predicate, Predicate::EvidenceConflict(_)))
        .ok_or("optional evidence condition")?
        .condition
        .clone();
    condition.predicate = Predicate::EvidenceConflict(EvidenceProvider::FearGreed);
    let mut native = axis_frame()?;
    let at = native.frame.decision_at;
    let missing = AxisAssessment::unavailable(AxisUnknownReason::Disabled);
    for (value, conflicts) in [(20, false), (80, true)] {
        native.context_evidence = Some(PackageEvidenceFrame {
            assessed_at: at,
            sentiment: assess_sentiment(
                &[SentimentRow {
                    at_us: at.0 - 1,
                    available_at_us: at.0,
                    value,
                }],
                at,
                &SentimentPolicy::INITIAL,
            ),
            liquidity: missing,
            cot: missing,
            oi_aggregate: missing,
        });
        let reading = native.read(A::Soft, &condition);
        assert_eq!(reading.truth, Truth::from_bool(conflicts));
        assert_eq!(
            reading.evidence.ok_or("typed context")?.source_at,
            Some(Ts(at.0 - 1))
        );
        assert!(native.providers_at.is_none());
    }
    native.frame.decision_at = Ts(at.0 + 2 * Dur::DAY.0 + 1);
    assert_eq!(
        native.read(A::Add, &condition).issue,
        Some(FactIssue::Expired)
    );
    native.context_evidence = None;
    assert_eq!(native.read(A::Soft, &condition).truth, Truth::Unknown);
    Ok(())
}

#[test]
fn stf_swing_observation_lasts_until_next_close_and_does_not_accept_m15() -> Fallible<()> {
    let bundle = body(|_| {})?;
    let condition = &bundle
        .ir()
        .conditions
        .iter()
        .find(|c| c.condition.id == "swing_k_trail")
        .ok_or("swing")?
        .condition;
    let mut frame = axis_frame()?;
    frame.new_trail_swing = Some(Px(105));
    frame.frame.decision_at = Ts(4 * HOUR + HOUR / 60);
    let reading = frame.read(A::Continuation, condition);
    assert_eq!(reading.truth, Truth::True);
    assert_eq!(reading.valid_until, Some(Ts(5 * HOUR)));
    frame.new_trail_swing = None;
    assert_eq!(frame.read(A::Continuation, condition).truth, Truth::False);
    frame.stf_swing_observed = false;
    assert_eq!(
        frame.read(A::Continuation, condition).issue,
        Some(FactIssue::Missing)
    );
    frame.stf_swing_observed = true;
    frame.frame.decision_at = Ts(5 * HOUR);
    assert_eq!(
        frame.read(A::Continuation, condition).issue,
        Some(FactIssue::Expired)
    );
    frame.frame.decision_at = Ts(4 * HOUR + HOUR / 60);
    frame.frame.bar = Some(crypto_domain::bar::BarRef::try_from(
        crypto_domain::bar::BarRefFields {
            symbol: crypto_domain::symbol::Symbol::BTC,
            tf: crypto_domain::time::Tf::M15,
            open_time: Ts(4 * HOUR - HOUR / 4),
            close_time: Ts(4 * HOUR),
        },
    )?);
    frame.new_trail_swing = Some(Px(105));
    assert_eq!(
        frame.read(A::Continuation, condition).issue,
        Some(FactIssue::Missing)
    );
    Ok(())
}

pub(super) fn event(hour: i64, kind: LevelEventKind, row: LsmRow) -> Fallible<LevelEvent> {
    Ok(LevelEvent::try_from(LevelEventFields {
        track_id: LevelTrackId(11),
        view_id: axis_frame()?.thesis.ok_or("proof")?.pinned_episode.view_id,
        stf: crypto_domain::time::Tf::H1,
        kind,
        lsm_row: row,
        held_shape: (kind == LevelEventKind::LevelHeld)
            .then_some(crypto_domain::level::HeldShape::Reject),
        gapped: false,
        retest_hold: false,
        retest: false,
        episode_id: EpisodeId(1),
        touch_id: Some(crypto_domain::ids::TouchId(1)),
        bar_ref: bar(hour)?,
        available_at: Ts(hour * HOUR),
    })?)
}

#[test]
fn pinned_death_requires_the_actual_owner_sequence_and_close_reference() -> Fallible<()> {
    let bundle = body(|_| {})?;
    let condition = &bundle
        .ir()
        .conditions
        .iter()
        .find(|c| c.condition.id == "hard_accept_against")
        .ok_or("condition")?
        .condition;
    let mut frame = axis_frame()?;
    let event = event(4, LevelEventKind::Accept, LsmRow::L10)?;
    let proof = frame.thesis.as_mut().ok_or("proof")?;
    proof.close_break = Some(self::event(3, LevelEventKind::CloseBreak, LsmRow::L05)?);
    proof.emissions = vec![ThesisEmission {
        event,
        death: Some(ThesisDeath::AcceptAgainst),
        signal: ThesisSignal {
            campaign_id: proof.campaign_id,
            kind: ThesisSignalKind::PairFired,
            level_event: event.idempotency_key(),
            pinned_episode: proof.pinned_episode,
        },
    }];
    assert_eq!(frame.read(A::Hard, condition).truth, Truth::True);
    frame.thesis.as_mut().ok_or("proof")?.close_break = None;
    assert_eq!(
        frame.read(A::Hard, condition).issue,
        Some(FactIssue::Missing)
    );
    let mut fields = self::event(3, LevelEventKind::CloseBreak, LsmRow::L05)?.into_fields();
    fields.episode_id = EpisodeId(99);
    frame.thesis.as_mut().ok_or("proof")?.close_break = Some(LevelEvent::try_from(fields)?);
    assert_eq!(
        frame.read(A::Hard, condition).issue,
        Some(FactIssue::InvalidObservation)
    );
    frame.thesis.as_mut().ok_or("proof")?.close_break =
        Some(self::event(3, LevelEventKind::CloseBreak, LsmRow::L05)?);
    frame.frame.decision_at = Ts(3 * HOUR);
    assert_eq!(
        frame.read(A::Hard, condition).issue,
        Some(FactIssue::Future)
    );
    frame.frame.decision_at = Ts(5 * HOUR);
    assert_eq!(frame.read(A::Hard, condition).truth, Truth::True);
    frame.closed_bar = None;
    frame.thesis.as_mut().ok_or("proof")?.observed_at = None;
    assert_eq!(frame.read(A::Hard, condition).truth, Truth::True);
    assert_eq!(frame.read(A::Hard, condition).valid_until, None);
    Ok(())
}

#[test]
fn mark_line_and_provider_readings_preserve_source_time_and_authority() -> Fallible<()> {
    use crypto_domain::capability::{Capability, CapabilityMask, MaskState};
    use crypto_domain::envelope::Provenance;
    use crypto_domain::num::{Dur, Rate};
    use crypto_scenario::evidence::{
        EvidenceContext, EvidenceInputs, EvidencePolicy, Reading, evaluate_evidence,
    };
    let bundle = body(|_| {})?;
    let find = |id: &str| {
        bundle
            .ir()
            .conditions
            .iter()
            .find(|c| c.condition.id == id)
            .map(|c| &c.condition)
            .ok_or("condition")
    };
    let emergency = find("emergency_e_rt")?;
    let mut frame = axis_frame()?;
    let at = frame.frame.decision_at;
    frame.mark = Some(ManagementMarkProof {
        minute: crypto_domain::bar::BarRef::try_from(crypto_domain::bar::BarRefFields {
            symbol: frame.frame.symbol,
            tf: crypto_domain::time::Tf::M1,
            open_time: Ts(at.0 - Dur::MINUTE.0),
            close_time: at,
        })?,
        source: MarkSource::MarkOfficial,
        union_last: false,
        line: StopLine {
            px: Px(95),
            version: 2,
        },
        effective_from: at,
        available_at: at,
        breached: true,
    });
    assert_eq!(frame.read(A::Emergency, emergency).truth, Truth::True);
    frame.mark.as_mut().ok_or("mark")?.available_at = Ts(at.0 + 1);
    assert_eq!(
        frame.read(A::Emergency, emergency).issue,
        Some(FactIssue::Future)
    );
    frame.mark.as_mut().ok_or("mark")?.available_at = at;
    frame.mark.as_mut().ok_or("mark")?.effective_from = Ts(at.0 + 1);
    assert_eq!(
        frame.read(A::Emergency, emergency).issue,
        Some(FactIssue::InvalidObservation)
    );
    let mask = CapabilityMask {
        entries: [(Capability::Funding, MaskState::Ready)]
            .into_iter()
            .collect(),
    };
    let inputs = EvidenceInputs {
        funding_rate: Some(Reading {
            value: Rate(1_000_000),
            available_at: at,
            provenance: Provenance::ADirect,
        }),
        ..EvidenceInputs::default()
    };
    let record = evaluate_evidence(
        EvidenceProvider::Rf4,
        &EvidenceContext {
            card_side: frame.frame.side,
            decision_at: at,
            mask: &mask,
            inputs: &inputs,
            policy: &EvidencePolicy::INITIAL,
        },
    );
    assert_eq!(record.verdict, EvidenceVerdict::Conflicting);
    frame.providers_at = Some(at);
    frame.providers = vec![record];
    let rf = find("evidence_rf4_conflict")?;
    assert_eq!(frame.read(A::Soft, rf).truth, Truth::True);
    assert_eq!(frame.read_program(rf).issue, Some(FactIssue::RecordOnly));
    assert_eq!(
        frame.read(A::Continuation, rf).issue,
        Some(FactIssue::Unsupported)
    );
    frame.providers.push(frame.providers[0].clone());
    assert_eq!(frame.read(A::Soft, rf).issue, Some(FactIssue::Ambiguous));
    frame.providers.pop();
    frame.providers[0].inputs[0].available_at = Ts(at.0 + 1);
    assert_eq!(frame.read(A::Soft, rf).issue, Some(FactIssue::Future));
    Ok(())
}
