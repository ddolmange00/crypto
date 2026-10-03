//! Same-close L06 HELD: actual native events, pinned shape, and canonical pair interpretation.
use super::*;
use crypto_map::lsm::lsm_pinned_step;
use crypto_scenario::thesis::{FirstFillHeldProof, ThesisPolicy, apply_first_fill_held};

#[test]
fn first_fill_held_reads_both_sides_and_refuses_foreign_future_or_unconfirmed_evidence()
-> TestResult {
    for (kind, side, prices) in [
        (CardKind::RB, Below, (10_050, 10_140, 9_960, 9_980)),
        (CardKind::SX, Above, (10_050, 10_150, 9_980, 10_120)),
    ] {
        let geometry = geom(10_000, 10_100)?;
        let witness = bar(Tf::H1, T0 + HOUR, prices)?;
        let lsm = LsmPolicy::v3_initial();
        let (post, events) = lsm_pinned_step(
            &live(LsmPhase::Testing, side)?,
            &geometry,
            PinnedBar::Close(StfClose::Closed {
                bar: &witness,
                range_source: RangeSource::Intrabar,
            }),
            &LsmContext {
                tick: Px(E8 / 10),
                available_at: witness.close_time()?,
            },
            &lsm,
        )?;
        let held = *events
            .iter()
            .find(|e| e.kind == LevelEventKind::LevelHeld)
            .ok_or("actual HELD")?;
        let thesis = create_pinned_thesis(CampaignId(3), &card(kind, Some(geometry))?, &post)?;
        let proof = FirstFillHeldProof {
            event: &held,
            bar: &witness,
            live_geom: &geometry,
            filled_at: witness.close_time()?,
        };
        let policy = ThesisPolicy::v3_initial();
        let (next, step) = apply_first_fill_held(&thesis, &proof, &lsm, &policy)?;
        assert!(next.dead && !next.risk_active);
        assert_eq!(kinds(&step), [PairFired]);
        assert_eq!(step.signals[0].death, Some(ThesisDeath::PairHeld));
        assert_eq!(step.signals[0].event, held);
        assert_eq!(
            next.track.progress.last_stf_close,
            post.progress.last_stf_close
        );
        assert_eq!(next.track.state.phase, post.state.phase);
        for change in 0..4 {
            let mut fields = held.into_fields();
            match change {
                0 => fields.touch_id = Some(TouchId(99)),
                1 => fields.track_id = LevelTrackId(99),
                2 => fields.episode_id = EpisodeId(99),
                _ => fields.available_at = Ts(held.available_at.0 + MINUTE),
            }
            let changed = LevelEvent::try_from(fields)?;
            assert!(
                apply_first_fill_held(
                    &thesis,
                    &FirstFillHeldProof {
                        event: &changed,
                        ..proof
                    },
                    &lsm,
                    &policy
                )
                .is_err()
            );
        }
        let mut fields = witness.clone().into_fields();
        fields.finalized = false;
        let pending = Bar::try_from(fields)?;
        assert!(
            apply_first_fill_held(
                &thesis,
                &FirstFillHeldProof {
                    bar: &pending,
                    ..proof
                },
                &lsm,
                &policy
            )
            .is_err()
        );
        let mut fields = witness.clone().into_fields();
        fields.close = px(10_050);
        let inside = Bar::try_from(fields)?;
        let mut post_inside = thesis.clone();
        post_inside.track.progress.prev_stf_close = Some(inside.close);
        assert!(
            apply_first_fill_held(
                &post_inside,
                &FirstFillHeldProof {
                    bar: &inside,
                    ..proof
                },
                &lsm,
                &policy
            )
            .is_err()
        );
        let moved = geom(9_940, 10_040)?;
        assert!(
            apply_first_fill_held(
                &thesis,
                &FirstFillHeldProof {
                    live_geom: &moved,
                    ..proof
                },
                &lsm,
                &policy
            )
            .is_err()
        );
        let mut accepted = thesis.clone();
        accepted.own_accept_seen = true;
        assert!(apply_first_fill_held(&accepted, &proof, &lsm, &policy).is_err());
        assert!(apply_first_fill_held(&next, &proof, &lsm, &policy).is_err());
    }
    Ok(())
}
