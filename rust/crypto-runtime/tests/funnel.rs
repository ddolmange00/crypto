//! Funnel identity (PLAN I32 C80-08; STRATEGY §10 EVID-01; review VER-11 "관측 적격 = Σ 단계별 탈락 +
//! 종결 + 진행 중"): per run, every creation candidate the book evaluated is dropped with a reason,
//! closed, or in progress; the books' open cards equal the in-progress count; and a refused stage
//! is counted at the stage that refused it.
mod kernel_fixture;

use crypto_runtime::replay::kernel_run::execute_kernel_run;
use kernel_fixture::*;

#[test]
fn c80_08_observed_equals_dropped_plus_closed_plus_in_progress_and_matches_the_books()
-> Fallible<()> {
    let outcome = execute_kernel_run(&lake_spec("funnel", AUG_20_2026, 7, true), None)?;
    let funnel = &outcome.funnel;
    assert!(funnel.violations.is_empty(), "{:?}", funnel.violations);
    assert!(funnel.identity_holds);
    assert_eq!(funnel.open_cards_match, Some(true));
    assert_eq!(
        funnel.observed_eligible,
        funnel.dropped_total + funnel.closed + funnel.in_progress
    );
    assert!(funnel.dropped_total > 0 && funnel.closed > 0, "{funnel:?}");
    Ok(())
}

#[test]
fn c80_08_under_genesis_kill_a_posted_stage_is_counted_at_the_approval_stage() -> Fallible<()> {
    let killed = execute_kernel_run(&lake_spec("funnel_kill", AUG_20_2026, 7, false), None)?;
    let refused: u64 = killed
        .funnel
        .stage_reasons
        .iter()
        .filter(|(key, _)| key.starts_with("approval:APPROVAL:Authority"))
        .map(|(_, count)| *count)
        .sum();
    assert!(refused > 0, "{:?}", killed.funnel.stage_reasons);
    Ok(())
}
