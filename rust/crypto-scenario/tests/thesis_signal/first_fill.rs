//! Same-close first-fill L14: native LSM events and existing SC-CORE pair reader.
use super::*;
use crypto_map::lsm::lsm_pinned_step;
use crypto_scenario::thesis::{FirstFillBreakFailProof, ThesisPolicy, apply_first_fill_break_fail};

#[test]
fn first_fill_l14_reads_actual_pair_and_refuses_missing_lineage_moved_band_or_future() -> TestResult
{
    for (kind, side, first, second) in [
        (
            CardKind::RB,
            Below,
            (10_050, 10_140, 10_040, 10_130),
            (10_130, 10_135, 10_030, 10_040),
        ),
        (
            CardKind::SX,
            Above,
            (10_050, 10_060, 9_960, 9_970),
            (9_970, 10_070, 9_965, 10_060),
        ),
    ] {
        let geometry = geom(10_000, 10_100)?;
        let start = live(LsmPhase::Testing, side)?;
        let break_bar = bar(Tf::H1, T0 + HOUR, first)?;
        let fail_bar = bar(Tf::H1, T0 + 2 * HOUR, second)?;
        let advance = |track: &LevelTrack, bar: &Bar| {
            lsm_pinned_step(
                track,
                &geometry,
                PinnedBar::Close(StfClose::Closed {
                    bar,
                    range_source: RangeSource::Intrabar,
                }),
                &LsmContext {
                    tick: Px(E8 / 10),
                    available_at: bar.close_time().unwrap(),
                },
                &LsmPolicy::v3_initial(),
            )
        };
        let (broken, events) = advance(&start, &break_bar)?;
        let close_break = *events
            .iter()
            .find(|e| e.kind == LevelEventKind::CloseBreak)
            .ok_or("actual CLOSE_BREAK")?;
        let (post, events) = advance(&broken, &fail_bar)?;
        let failure = *events
            .iter()
            .find(|e| e.kind == LevelEventKind::BreakFail)
            .ok_or("actual L14")?;
        let thesis = create_pinned_thesis(CampaignId(3), &card(kind, Some(geometry))?, &post)?;
        let policy = ThesisPolicy::v3_initial();
        let proof = FirstFillBreakFailProof {
            event: &failure,
            close_break: &close_break,
            bar: &fail_bar,
            break_bar: &break_bar,
            live_geom: &geometry,
            filled_at: fail_bar.close_time()?,
        };
        let (next, step) = apply_first_fill_break_fail(&thesis, &proof, &policy)?;
        assert!(next.dead && !next.risk_active);
        assert_eq!(kinds(&step), [PairFired]);
        assert_eq!(step.signals[0].death, Some(ThesisDeath::BreakFail));
        assert_eq!(step.signals[0].event, failure);
        assert_eq!(next.track.state.episode_id, post.state.episode_id);
        assert_eq!(
            next.track.progress.last_stf_close,
            post.progress.last_stf_close
        );
        let mut historical = fail_bar.clone().into_fields();
        historical.late = true;
        let historical = Bar::try_from(historical)?;
        assert!(
            apply_first_fill_break_fail(
                &thesis,
                &FirstFillBreakFailProof {
                    bar: &historical,
                    ..proof
                },
                &policy
            )?
            .0
            .dead
        );
        for change in 0..4 {
            let mut fields = failure.into_fields();
            match change {
                0 => fields.touch_id = Some(TouchId(99)),
                1 => fields.track_id = LevelTrackId(99),
                2 => fields.episode_id = EpisodeId(99),
                _ => fields.available_at = Ts(failure.available_at.0 + MINUTE),
            }
            let changed = LevelEvent::try_from(fields)?;
            assert!(
                apply_first_fill_break_fail(
                    &thesis,
                    &FirstFillBreakFailProof {
                        event: &changed,
                        ..proof
                    },
                    &policy
                )
                .is_err()
            );
        }
        let mut fields = close_break.into_fields();
        fields.episode_id = EpisodeId(99);
        let old = LevelEvent::try_from(fields)?;
        assert!(
            apply_first_fill_break_fail(
                &thesis,
                &FirstFillBreakFailProof {
                    close_break: &old,
                    ..proof
                },
                &policy
            )
            .is_err()
        );
        let mut fields = close_break.into_fields();
        fields.lsm_row = crypto_domain::level::LsmRow::L03;
        fields.gapped = true;
        let gap = LevelEvent::try_from(fields)?;
        assert!(
            apply_first_fill_break_fail(
                &thesis,
                &FirstFillBreakFailProof {
                    close_break: &gap,
                    ..proof
                },
                &policy
            )
            .is_err()
        );
        let moved = geom(9_940, 10_040)?;
        assert!(
            apply_first_fill_break_fail(
                &thesis,
                &FirstFillBreakFailProof {
                    live_geom: &moved,
                    ..proof
                },
                &policy
            )
            .is_err()
        );
        assert!(
            apply_first_fill_break_fail(
                &thesis,
                &FirstFillBreakFailProof {
                    filled_at: Ts(failure.available_at.0 - MINUTE),
                    ..proof
                },
                &policy
            )
            .is_err()
        );
        let mut unavailable = fail_bar.clone().into_fields();
        unavailable.finalized = false;
        let unavailable = Bar::try_from(unavailable)?;
        assert!(
            apply_first_fill_break_fail(
                &thesis,
                &FirstFillBreakFailProof {
                    bar: &unavailable,
                    ..proof
                },
                &policy
            )
            .is_err()
        );
        let mut accepted = thesis.clone();
        accepted.own_accept_seen = true;
        assert!(apply_first_fill_break_fail(&accepted, &proof, &policy).is_err());
    }
    Ok(())
}
