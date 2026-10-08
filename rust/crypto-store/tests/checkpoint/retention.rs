use super::*;
use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::days_from_civil;
use crypto_store::checkpoint::{
    CheckpointRetentionPolicy, DatedCheckpoint, select_checkpoint_retention,
};

fn row(
    seq: u64,
    year: i64,
    month: u32,
    day: u32,
    hour: i64,
) -> Result<DatedCheckpoint, Box<dyn Error>> {
    let hash = Digest32(tagged_hash("fixture", &seq.to_le_bytes()));
    Ok(DatedCheckpoint {
        seq,
        available_at: Ts(days_from_civil(year, month, day)? * Dur::DAY.0 + hour * Dur::HOUR.0),
        file: CheckpointFile {
            sha256: hash,
            path: format!("checkpoints/{}.cpipc", hash.to_hex()),
            bytes: 1,
        },
    })
}

#[test]
fn recent_daily_and_monthly_keeps_are_distinct_across_leap_month_and_utc_boundary() -> TestResult {
    let mut rows = vec![
        row(1, 2024, 1, 30, 1)?,
        row(2, 2024, 1, 31, 23)?,
        row(3, 2024, 2, 1, 0)?,
        row(4, 2024, 2, 29, 23)?,
        row(5, 2024, 3, 1, 23)?,
    ];
    for day in 2..=31 {
        rows.push(row(rows.len() as u64 + 1, 2024, 3, day, 0)?);
        rows.push(row(rows.len() as u64 + 1, 2024, 3, day, 23)?);
    }
    let at = rows.last().ok_or("fixture dates missing")?.available_at;
    let selected =
        select_checkpoint_retention(rows.clone(), at, CheckpointRetentionPolicy::INITIAL)?;
    assert_eq!(selected.iter().filter(|r| r.recent).count(), 48);
    assert_eq!(selected.iter().filter(|r| r.daily).count(), 30);
    assert_eq!(
        selected
            .iter()
            .filter(|r| r.monthly_sor)
            .map(|r| r.checkpoint.seq)
            .collect::<Vec<_>>(),
        vec![2, 4, 65]
    );
    assert!(!selected[4].daily); // March 1 lies outside [March 2, March 31].
    assert!(selected[6].daily && !selected[6].recent);
    let next_day = Ts(at.0 + Dur::HOUR.0);
    let advanced = select_checkpoint_retention(rows, next_day, CheckpointRetentionPolicy::INITIAL)?;
    assert!(!advanced[6].daily); // At April 1 midnight, March 2 expires from the daily set.
    assert!(advanced[64].monthly_sor); // March SOR remains when the month closes.
    Ok(())
}

#[test]
fn repeated_or_backward_event_times_do_not_replace_a_later_monthly_fact() -> TestResult {
    let rows = vec![
        row(1, 2024, 3, 31, 23)?,
        row(2, 2024, 3, 31, 22)?,
        row(3, 2024, 3, 31, 23)?,
    ];
    let at = rows[0].available_at;
    let selected = select_checkpoint_retention(rows, at, CheckpointRetentionPolicy::INITIAL)?;
    assert_eq!(
        selected
            .iter()
            .filter(|r| r.daily || r.monthly_sor)
            .map(|r| r.checkpoint.seq)
            .collect::<Vec<_>>(),
        vec![3]
    );
    assert!(selected.iter().all(|r| r.recent));
    Ok(())
}

#[test]
fn inventory_limit_future_or_duplicate_row_refuses_instead_of_truncating() -> TestResult {
    let first = row(1, 2024, 3, 31, 0)?;
    let second = row(2, 2024, 3, 31, 1)?;
    let policy = CheckpointRetentionPolicy::INITIAL;
    assert!(select_checkpoint_retention(vec![second.clone()], first.available_at, policy).is_err());
    assert!(
        select_checkpoint_retention(
            vec![first.clone(), first.clone()],
            second.available_at,
            policy
        )
        .is_err()
    );
    assert!(
        select_checkpoint_retention(
            vec![first, second.clone()],
            second.available_at,
            CheckpointRetentionPolicy {
                max_pointers: 1,
                ..policy
            }
        )
        .is_err()
    );
    let mut large = second;
    large.file.bytes = policy.alert_bytes + 1;
    let selected = select_checkpoint_retention(vec![large.clone()], large.available_at, policy)?;
    assert!(selected[0].logical_size_alert && selected[0].recent && selected[0].monthly_sor);
    Ok(())
}
