//! Exact B management declarations: LSM episode transitions, target sequences and when authority.
use super::axes::{axis_frame, event};
use super::{Fallible, HOUR, bar};
use crypto_domain::campaign::{TEvent, ThesisDeath};
use crypto_domain::ids::EpisodeId;
use crypto_domain::level::{LevelEventKind as L, LsmRow};
use crypto_domain::num::{Px, Ts};
use crypto_domain::scenario::{CardKind, ZoneBand};
use crypto_domain::strategy::AvailablePrimitives;
use crypto_domain::trigger::{ThesisSignal, ThesisSignalKind};
use crypto_scenario::bundle::management_axes::ManagementAxis as A;
use crypto_scenario::bundle::management_event_conditions::{
    PinnedVoidProof, TargetAxisProof, TargetEventProof,
};
use crypto_scenario::bundle::program::{FactIssue, Truth};
use crypto_scenario::bundle::{CompiledBundle, compile_bundle};
use crypto_scenario::cards::ScenarioPolicy;
use crypto_scenario::recipe::{CampaignCommonBounds, RecipeCatalog, compile_package};
use crypto_scenario::thesis::ThesisEmission;

fn body() -> Fallible<CompiledBundle> {
    let mut recipes = RecipeCatalog::default();
    recipes.insert(compile_package(include_str!(
        "../../../../strategies/packages/B/1.0.0/strategy.toml"
    ))?)?;
    Ok(compile_bundle(
        include_str!("../../../../strategies/packages/REFERENCE_B/0.11.0/bundle.toml"),
        &recipes,
        &AvailablePrimitives::v3_initial("crypto-runtime.kernel.v19"),
        &CampaignCommonBounds::INITIAL,
        &ScenarioPolicy::v3_initial(),
    )?)
}

fn condition<'a>(
    body: &'a CompiledBundle,
    id: &str,
) -> Fallible<&'a crypto_scenario::recipe::package::Condition> {
    Ok(&body
        .ir()
        .conditions
        .iter()
        .find(|c| c.condition.id == id)
        .ok_or("condition")?
        .condition)
}

#[test]
fn hard_union_false_is_observed_and_real_touch_or_l14_lineage_is_required() -> Fallible<()> {
    let body = body()?;
    let mut f = axis_frame()?;
    f.thesis.as_mut().ok_or("proof")?.card_kind = CardKind::RB;
    assert_eq!(
        f.read(A::Hard, condition(&body, "hard_retest_hold")?).truth,
        Truth::False
    );
    let e = event(4, L::LevelHeld, LsmRow::L06)?;
    let p = f.thesis.as_mut().ok_or("proof")?;
    p.emissions = vec![ThesisEmission {
        event: e,
        death: Some(ThesisDeath::PairHeld),
        signal: ThesisSignal {
            campaign_id: p.campaign_id,
            kind: ThesisSignalKind::PairFired,
            level_event: e.idempotency_key(),
            pinned_episode: p.pinned_episode,
        },
    }];
    let held = condition(&body, "hard_held_against")?;
    assert_eq!(f.read(A::Hard, held).issue, Some(FactIssue::Missing));
    f.thesis.as_mut().ok_or("proof")?.touch = Some(event(2, L::Touch, LsmRow::L03)?);
    assert_eq!(f.read(A::Hard, held).truth, Truth::True);
    f.frame.opened_at = Ts(4 * HOUR);
    assert_eq!(f.read(A::Hard, held).truth, Truth::True);
    f.thesis.as_mut().ok_or("proof")?.touch = None;
    assert_eq!(f.read(A::Hard, held).issue, Some(FactIssue::Missing));
    f.thesis.as_mut().ok_or("proof")?.touch = Some(event(2, L::Touch, LsmRow::L03)?);
    let mut fields = event(4, L::BreakFail, LsmRow::L14)?.into_fields();
    fields.episode_id = EpisodeId(2); // L14 starts the next TESTING episode.
    let e = crypto_domain::level::LevelEvent::try_from(fields)?;
    let p = f.thesis.as_mut().ok_or("proof")?;
    p.close_break = Some(event(3, L::CloseBreak, LsmRow::L05)?);
    p.emissions[0] = ThesisEmission {
        event: e,
        death: Some(ThesisDeath::BreakFail),
        signal: ThesisSignal {
            campaign_id: p.campaign_id,
            kind: ThesisSignalKind::PairFired,
            level_event: e.idempotency_key(),
            pinned_episode: p.pinned_episode,
        },
    };
    let failed = condition(&body, "hard_break_fail_against")?;
    let mut wrong = p.close_break.ok_or("prior")?.into_fields();
    f.frame.opened_at = Ts(4 * HOUR);
    assert_eq!(f.read(A::Hard, failed).truth, Truth::True);
    f.frame.opened_at = Ts(5 * HOUR);
    assert_eq!(
        f.read(A::Hard, failed).issue,
        Some(FactIssue::InvalidObservation)
    );
    f.frame.opened_at = Ts(4 * HOUR);
    wrong.touch_id = Some(crypto_domain::ids::TouchId(99));
    assert_eq!(f.read_program(failed).truth, Truth::True);
    f.thesis.as_mut().ok_or("proof")?.close_break =
        Some(crypto_domain::level::LevelEvent::try_from(wrong)?);
    assert_eq!(
        f.read(A::Hard, failed).issue,
        Some(FactIssue::InvalidObservation)
    );
    f.thesis.as_mut().ok_or("proof")?.observed_at = None;
    assert_eq!(
        f.read(A::Hard, condition(&body, "hard_retest_hold")?).issue,
        Some(FactIssue::Missing)
    );
    Ok(())
}

#[test]
fn break_void_keeps_its_actual_predecessor_until_new_episode() -> Fallible<()> {
    let body = body()?;
    let c = condition(&body, "break_void")?;
    let mut f = axis_frame()?;
    let void = PinnedVoidProof {
        event: event(4, L::BreakVoid, LsmRow::L13)?,
        close_break: Some(event(2, L::CloseBreak, LsmRow::L05)?),
    };
    f.thesis.as_mut().ok_or("proof")?.break_void = Some(void);
    assert_eq!(f.read(A::Add, c).truth, Truth::True);
    assert_eq!(f.read_program(c).truth, Truth::True);
    f.frame.decision_at = Ts(5 * HOUR);
    f.closed_bar = Some(bar(5)?);
    f.thesis.as_mut().ok_or("proof")?.observed_at = Some(Ts(5 * HOUR));
    assert_eq!(
        f.read(A::Add, c).truth,
        Truth::True,
        "NEW_EPISODE is not next-close expiry"
    );
    f.closed_bar = None;
    f.thesis.as_mut().ok_or("proof")?.observed_at = None;
    assert_eq!(f.read_program(c).truth, Truth::True);
    assert_eq!(f.read_program(c).valid_until, None);
    f.closed_bar = Some(bar(5)?);
    f.thesis.as_mut().ok_or("proof")?.observed_at = Some(Ts(5 * HOUR));
    f.thesis.as_mut().ok_or("proof")?.current_episode = EpisodeId(2);
    assert_eq!(f.read(A::Add, c).truth, Truth::False);
    f.thesis.as_mut().ok_or("proof")?.current_episode = EpisodeId(1);
    let mut gap = event(2, L::CloseBreak, LsmRow::L03)?.into_fields();
    gap.gapped = true;
    f.thesis
        .as_mut()
        .ok_or("proof")?
        .break_void
        .as_mut()
        .ok_or("void")?
        .close_break = Some(crypto_domain::level::LevelEvent::try_from(gap)?);
    assert_eq!(f.read_program(c).issue, Some(FactIssue::InvalidObservation));
    f.thesis
        .as_mut()
        .ok_or("proof")?
        .break_void
        .as_mut()
        .ok_or("void")?
        .close_break = None;
    assert_eq!(f.read(A::Add, c).issue, Some(FactIssue::Missing));
    Ok(())
}

#[test]
fn target_sequence_matches_actual_common_direction_and_cannot_invent_accept() -> Fallible<()> {
    let body = body()?;
    let mut f = axis_frame()?;
    let e = event(4, L::Accept, LsmRow::L10)?;
    f.target = Some(TargetAxisProof {
        view_id: e.view_id,
        track_id: e.track_id,
        zone: ZoneBand {
            lo: Px(100),
            hi: Px(110),
        },
        observed_at: Some(Ts(4 * HOUR)),
        close_break: Some(event(3, L::CloseBreak, LsmRow::L05)?),
        accepted: None,
        event: Some(TargetEventProof {
            event: e,
            oriented: TEvent::Accept,
            predecessor: Some(event(3, L::CloseBreak, LsmRow::L05)?),
        }),
    });
    let accept = condition(&body, "proof_t_accept")?;
    assert_eq!(f.read(A::Continuation, accept).truth, Truth::True);
    assert_eq!(f.read_program(accept).truth, Truth::True);
    f.target.as_mut().ok_or("target")?.observed_at = None;
    assert_eq!(f.read_program(accept).issue, Some(FactIssue::Missing));
    f.target.as_mut().ok_or("target")?.observed_at = Some(Ts(4 * HOUR));
    assert_eq!(f.read_program(accept).truth, Truth::True);
    f.target
        .as_mut()
        .ok_or("target")?
        .event
        .as_mut()
        .ok_or("event")?
        .oriented = TEvent::None;
    assert_eq!(f.read(A::Continuation, accept).truth, Truth::False);
    let mut fields = e.into_fields();
    fields.lsm_row = LsmRow::L11;
    fields.retest_hold = true;
    let retest = crypto_domain::level::LevelEvent::try_from(fields)?;
    f.target.as_mut().ok_or("target")?.event = Some(TargetEventProof {
        event: retest,
        oriented: TEvent::RetestHold,
        predecessor: None,
    });
    let held = condition(&body, "proof_retest_hold")?;
    assert_eq!(
        f.read(A::Continuation, held).issue,
        Some(FactIssue::Missing)
    );
    f.target.as_mut().ok_or("target")?.accepted = Some(event(2, L::Accept, LsmRow::L10)?);
    f.target
        .as_mut()
        .ok_or("target")?
        .event
        .as_mut()
        .ok_or("event")?
        .predecessor = Some(event(2, L::Accept, LsmRow::L10)?);
    assert_eq!(f.read(A::Continuation, held).truth, Truth::True);
    assert_eq!(
        f.read(A::Continuation, condition(&body, "proof_retest_reject")?)
            .truth,
        Truth::False
    );
    f.target
        .as_mut()
        .ok_or("target")?
        .event
        .as_mut()
        .ok_or("event")?
        .event = event(5, L::Accept, LsmRow::L10)?;
    assert_eq!(f.read(A::Continuation, held).issue, Some(FactIssue::Future));
    Ok(())
}

#[test]
fn held_target_retest_requires_accepted_lineage_for_both_sides_even_without_declared_sequence()
-> Fallible<()> {
    use crypto_domain::ids::LevelTrackId;
    use crypto_domain::symbol::Side;
    let body = body()?;
    for (side, id, other) in [
        (Side::Long, "proof_retest_hold", "proof_retest_reject"),
        (Side::Short, "proof_retest_reject", "proof_retest_hold"),
    ] {
        let mut f = axis_frame()?;
        f.frame.side = side;
        let mut fields = event(4, L::LevelHeld, LsmRow::L06)?.into_fields();
        fields.episode_id = EpisodeId(2);
        let held = crypto_domain::level::LevelEvent::try_from(fields)?;
        let accepted = event(3, L::Accept, LsmRow::L10)?;
        f.target = Some(TargetAxisProof {
            view_id: held.view_id,
            track_id: held.track_id,
            zone: ZoneBand {
                lo: Px(100),
                hi: Px(110),
            },
            observed_at: Some(Ts(4 * HOUR)),
            close_break: None,
            accepted: Some(accepted),
            event: Some(TargetEventProof {
                event: held,
                oriented: TEvent::RetestHold,
                predecessor: Some(accepted),
            }),
        });
        let mut c = condition(&body, id)?.clone();
        assert_eq!(f.read_program(&c).truth, Truth::True);
        assert_eq!(f.read_program(condition(&body, other)?).truth, Truth::False);
        c.required_sequence.clear();
        assert_eq!(f.read_program(&c).truth, Truth::True);
        f.target
            .as_mut()
            .ok_or("target")?
            .event
            .as_mut()
            .ok_or("event")?
            .predecessor = None;
        assert_eq!(f.read_program(&c).issue, Some(FactIssue::Missing));
        for (prior, issue) in [
            (event(5, L::Accept, LsmRow::L10)?, FactIssue::Future),
            (
                event(3, L::CloseBreak, LsmRow::L05)?,
                FactIssue::InvalidObservation,
            ),
        ] {
            f.target
                .as_mut()
                .ok_or("target")?
                .event
                .as_mut()
                .ok_or("event")?
                .predecessor = Some(prior);
            assert_eq!(f.read_program(&c).issue, Some(issue));
        }
        let mut wrong = accepted.into_fields();
        wrong.track_id = LevelTrackId(99);
        f.target
            .as_mut()
            .ok_or("target")?
            .event
            .as_mut()
            .ok_or("event")?
            .predecessor = Some(crypto_domain::level::LevelEvent::try_from(wrong)?);
        assert_eq!(
            f.read_program(&c).issue,
            Some(FactIssue::InvalidObservation)
        );
        let mut wrong = accepted.into_fields();
        wrong.episode_id = EpisodeId(3);
        f.target
            .as_mut()
            .ok_or("target")?
            .event
            .as_mut()
            .ok_or("event")?
            .predecessor = Some(crypto_domain::level::LevelEvent::try_from(wrong)?);
        assert_eq!(
            f.read_program(&c).issue,
            Some(FactIssue::InvalidObservation)
        );
        f.target
            .as_mut()
            .ok_or("target")?
            .event
            .as_mut()
            .ok_or("event")?
            .predecessor = Some(accepted);
        f.target.as_mut().ok_or("target")?.observed_at = None;
        assert_eq!(f.read_program(&c).issue, Some(FactIssue::Missing));
    }
    Ok(())
}
