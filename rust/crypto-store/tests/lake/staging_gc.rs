//! Abandoned lake staging (ARCHITECTURE.md §3-2 row g, T113; `crypto_store::lake::staging_gc`):
//! the marker-less 3-day rule per staging directory, `.inflight/` as content of its job, the
//! per-file rule under `_download/`, plain files and links never touched, removal only under the
//! lake writer lock. Ages are file modification times, so the clocks here are the wall clock.
use std::fs::{self, File, OpenOptions};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use crypto_domain::symbol::Symbol;
use crypto_store::lake::{
    LakeStagingCleanup, execute_lake_staging_cleanup, find_lake_orphan_staging,
};
use crypto_store::retention::{ORPHAN_STAGING_TTL_MS, UNMARKED_STAGING_TTL_MS};
use tempfile::TempDir;

use crate::fixture::{AnyResult, JAN_31, Job, Lake, TestResult, bars};

/// Margin around a TTL boundary for the file clock.
const MARGIN_MS: i64 = 60_000;
const DAY_MS: i64 = 86_400_000;

fn read_wall_clock_ms() -> AnyResult<i64> {
    Ok(i64::try_from(
        SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis(),
    )?)
}

fn write_file(path: &Path, bytes: &[u8]) -> TestResult {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(path, bytes)?;
    Ok(())
}

/// Sets the modification time of the file `path` to `at_ms` (ms since the epoch).
fn set_modified_ms(path: &Path, at_ms: i64) -> TestResult {
    let at = UNIX_EPOCH + Duration::from_millis(u64::try_from(at_ms)?);
    OpenOptions::new()
        .write(true)
        .open(path)?
        .set_modified(at)?;
    Ok(())
}

/// `root` joined with the `/`-separated `relative`.
fn build_path(root: &Path, relative: &str) -> PathBuf {
    relative
        .split('/')
        .fold(root.to_path_buf(), |path, segment| path.join(segment))
}

/// Directory link `link` → `target`: symlink on Unix, junction on Windows (no privilege needed).
fn create_dir_link(link: &Path, target: &Path) -> TestResult {
    #[cfg(unix)]
    std::os::unix::fs::symlink(target, link)?;
    #[cfg(windows)]
    {
        let output = std::process::Command::new("cmd")
            .args(["/C", "mklink", "/J"])
            .arg(link)
            .arg(target)
            .output()?;
        if !output.status.success() {
            return Err(format!("mklink /J failed: {output:?}").into());
        }
    }
    Ok(())
}

fn removed(paths: Vec<PathBuf>) -> LakeStagingCleanup {
    LakeStagingCleanup::Removed {
        removed: paths,
        failed: Vec::new(),
    }
}

fn sorted(mut paths: Vec<PathBuf>) -> Vec<PathBuf> {
    paths.sort();
    paths
}

#[test]
fn a_staging_directory_quiet_for_three_days_is_removed_and_plain_files_and_links_stay() -> TestResult
{
    let lake = Lake::new()?;
    let staging = lake.lake.join("_staging");
    let job = Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 10)])?;
    // Left by crashes: a Python partial job (holding a link to data outside the staging area) and
    // a compaction's in-flight directory.
    let partial = staging.join(".partial-binance_um-BTC-bars_1m-0123456789abcdef-deadbeef");
    write_file(&partial.join("part-000000.arrows"), b"partial")?;
    let outside = lake.root.join("outside");
    write_file(&outside.join("precious.txt"), b"not staging")?;
    create_dir_link(&partial.join("linked"), &outside)?;
    let compact = staging.join(".compact");
    write_file(&compact.join("part-000002-0000.parquet"), b"partial")?;
    let loose = staging.join("loose.txt");
    write_file(&loose, b"a plain file directly under _staging")?;
    let top_link = staging.join("outside-link");
    create_dir_link(&top_link, &outside)?;
    let written_at = read_wall_clock_ms()?;

    // Before the 3 quiet days nothing is due: no lock taken, no byte written.
    let before = written_at + UNMARKED_STAGING_TTL_MS - MARGIN_MS;
    assert!(find_lake_orphan_staging(&lake.lake, before)?.is_empty());
    assert_eq!(
        execute_lake_staging_cleanup(&lake.lake, before)?,
        removed(Vec::new())
    );
    let lock = lake.lake.join(".writer.lock");
    assert!(!lock.exists(), "a run with nothing due took the lock");

    // After them the three go; a directory that changed within the TTL stays.
    let after = read_wall_clock_ms()? + UNMARKED_STAGING_TTL_MS + MARGIN_MS;
    let fresh = staging.join("binance_um-ETH-bars_1m-fedcba9876543210");
    write_file(&fresh.join("job.json"), b"{}")?;
    set_modified_ms(&fresh.join("job.json"), after)?;
    let expected = sorted(vec![job, partial, compact]);
    assert_eq!(find_lake_orphan_staging(&lake.lake, after)?, expected);
    assert_eq!(
        execute_lake_staging_cleanup(&lake.lake, after)?,
        removed(expected.clone())
    );
    assert!(expected.iter().all(|path| !path.exists()), "{expected:?}");
    assert!(
        fresh.exists(),
        "a directory changed within the TTL was removed"
    );
    assert!(loose.exists(), "a plain file under _staging was touched");
    assert!(
        fs::symlink_metadata(&top_link).is_ok(),
        "a link under _staging was touched"
    );
    assert!(
        outside.join("precious.txt").exists(),
        "the removal followed a link"
    );
    assert!(lock.exists(), "the removal ran without the writer lock");
    Ok(())
}

#[test]
fn an_inflight_directory_is_content_of_its_job_and_no_24h_marker() -> TestResult {
    let lake = Lake::new()?;
    let job = Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 10)])?;
    // What a crashed ingest leaves: a part in the job's in-flight directory.
    let inflight_part = job.join(".inflight").join("part-000001-0000.parquet");
    write_file(&inflight_part, b"partial")?;
    let now = read_wall_clock_ms()?;

    // Not the 24h rule of a crypto-store job, and never a unit of its own.
    let day_later = now + ORPHAN_STAGING_TTL_MS + MARGIN_MS;
    assert!(find_lake_orphan_staging(&lake.lake, day_later)?.is_empty());
    // Its files count in the job's quiet time: a crash two days later keeps the job longer.
    let crashed_at = now + 2 * DAY_MS;
    set_modified_ms(&inflight_part, crashed_at)?;
    let three_days_later = now + UNMARKED_STAGING_TTL_MS + MARGIN_MS;
    assert!(find_lake_orphan_staging(&lake.lake, three_days_later)?.is_empty());
    let due_at = crashed_at + UNMARKED_STAGING_TTL_MS + MARGIN_MS;
    assert_eq!(
        find_lake_orphan_staging(&lake.lake, due_at)?,
        vec![job.clone()]
    );
    assert_eq!(
        execute_lake_staging_cleanup(&lake.lake, due_at)?,
        removed(vec![job.clone()])
    );
    assert!(!job.exists(), "the job and its in-flight directory stayed");
    Ok(())
}

#[test]
fn download_files_age_one_by_one_and_their_directories_stay() -> TestResult {
    let lake = Lake::new()?;
    let venue = build_path(&lake.lake, "_staging/_download/binance_um");
    let stale = build_path(&venue, "monthly/klines/BTCUSDT/1m/BTCUSDT-1m-2024-01.zip");
    let in_progress = build_path(
        &venue,
        "daily/klines/BTCUSDT/1m/BTCUSDT-1m-2026-09-23.zip.part",
    );
    let manifest = venue.join("download_manifest.json");
    for path in [&stale, &in_progress, &manifest] {
        write_file(path, b"zip")?;
    }
    let now = read_wall_clock_ms()?;
    set_modified_ms(&stale, now - 10 * DAY_MS)?;

    // One stale download goes although the same venue tree has fresh files.
    let soon = now + MARGIN_MS;
    assert_eq!(
        find_lake_orphan_staging(&lake.lake, soon)?,
        vec![stale.clone()]
    );
    assert_eq!(
        execute_lake_staging_cleanup(&lake.lake, soon)?,
        removed(vec![stale.clone()])
    );
    assert!(!stale.exists());
    assert!(
        in_progress.exists() && manifest.exists(),
        "a fresh download was removed"
    );
    let stale_dir = stale.parent().ok_or("no parent")?;
    assert!(stale_dir.is_dir(), "a download directory was removed");

    // Once quiet, the other files go too; directories are never listed or removed.
    let later = now + UNMARKED_STAGING_TTL_MS + MARGIN_MS;
    let rest = sorted(vec![in_progress, manifest]);
    assert_eq!(find_lake_orphan_staging(&lake.lake, later)?, rest);
    assert_eq!(
        execute_lake_staging_cleanup(&lake.lake, later)?,
        removed(rest)
    );
    assert!(stale_dir.is_dir() && venue.join("daily").is_dir());
    Ok(())
}

#[test]
fn a_held_writer_lock_skips_the_cleanup_without_waiting() -> TestResult {
    let lake = Lake::new()?;
    let job = Job::bars(Symbol::BTC, "a").stage(&lake.lake, &[bars(JAN_31, 10)])?;
    let after = read_wall_clock_ms()? + UNMARKED_STAGING_TTL_MS + MARGIN_MS;
    let lock = lake.lake.join(".writer.lock");
    let holder = File::create(&lock)?;
    holder.try_lock()?;
    assert_eq!(
        execute_lake_staging_cleanup(&lake.lake, after)?,
        LakeStagingCleanup::WriterBusy {
            lock,
            due: vec![job.clone()],
        }
    );
    assert!(job.exists(), "removed while an ingest held the lock");
    drop(holder);
    assert_eq!(
        execute_lake_staging_cleanup(&lake.lake, after)?,
        removed(vec![job.clone()])
    );
    assert!(!job.exists());
    Ok(())
}

#[test]
fn a_missing_lake_root_is_nothing_to_do_and_stays_missing() -> TestResult {
    let dir = TempDir::new()?;
    let lake_root = build_path(dir.path(), "data/lake");
    let far = read_wall_clock_ms()? + 100 * DAY_MS;
    assert!(find_lake_orphan_staging(&lake_root, far)?.is_empty());
    assert_eq!(
        execute_lake_staging_cleanup(&lake_root, far)?,
        removed(Vec::new())
    );
    assert!(
        !dir.path().join("data").exists(),
        "the cleanup created a path"
    );
    Ok(())
}

/// Windows: a file held open without delete sharing cannot be removed; the run reports it with
/// the error and still removes the other due entries (the next run retries it).
#[cfg(windows)]
#[test]
fn an_entry_that_cannot_be_removed_is_reported_and_the_others_still_go() -> TestResult {
    use std::os::windows::fs::OpenOptionsExt;

    let lake = Lake::new()?;
    let downloads = build_path(&lake.lake, "_staging/_download/binance_um");
    let (held, other) = (downloads.join("held.zip"), downloads.join("other.zip"));
    write_file(&held, b"zip")?;
    write_file(&other, b"zip")?;
    let after = read_wall_clock_ms()? + UNMARKED_STAGING_TTL_MS + MARGIN_MS;
    let holder = OpenOptions::new().read(true).share_mode(0).open(&held)?;
    let outcome = execute_lake_staging_cleanup(&lake.lake, after)?;
    let LakeStagingCleanup::Removed {
        removed: gone,
        failed,
    } = &outcome
    else {
        return Err(format!("{outcome:?}").into());
    };
    assert_eq!(gone, &vec![other.clone()]);
    assert_eq!(
        failed.iter().map(|(path, _)| path).collect::<Vec<_>>(),
        vec![&held]
    );
    drop(holder);
    assert!(held.exists() && !other.exists());
    assert_eq!(
        execute_lake_staging_cleanup(&lake.lake, after)?,
        removed(vec![held.clone()])
    );
    Ok(())
}
