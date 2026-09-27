//! Tape segment layout under the Tape root (production `data/runtime_v3/tape`, ARCHITECTURE.md
//! §3-2 row h): `<yyyymmdd>/<HH>-<seg:04>.arrows`, one Arrow IPC stream per segment, plus the
//! writer lock `.writer.lock` at the root.
//!
//! Decision (canon: `<yyyymmdd>/<HH>.arrows`): an IPC stream cannot be reopened for append after
//! a crash (its last message may be torn) and a segment is size-bounded, so one UTC hour holds
//! segments `-0000`, `-0001`, … in order; the hour's seal job reads them all. Segment order =
//! (day, hour, seg).
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use crypto_domain::num::{Dur, Ts};
use crypto_domain::time::civil_from_days;

use super::error::TapeError;

pub const SEGMENT_SUFFIX: &str = ".arrows";
pub const TAPE_WRITER_LOCK: &str = ".writer.lock";
const SEGMENT_DIGITS: usize = 4;
/// Largest segment index a 4-digit name holds; the writer refuses to roll beyond it.
pub const MAX_SEGMENT_INDEX: u16 = 9_999;
const HOURS_PER_DAY: i64 = 24;

/// Position of a segment: UTC day number (days since 1970-01-01), hour, index in the hour.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct SegmentId {
    pub day: i64,
    pub hour: u8,
    pub seg: u16,
}

impl SegmentId {
    /// First segment of the UTC hour holding `at`.
    pub fn hour_of(at: Ts) -> SegmentId {
        let hours = at.0.div_euclid(Dur::HOUR.0);
        SegmentId {
            day: hours.div_euclid(HOURS_PER_DAY),
            hour: u8::try_from(hours.rem_euclid(HOURS_PER_DAY)).unwrap_or(0),
            seg: 0,
        }
    }

    pub fn is_same_hour(&self, other: &SegmentId) -> bool {
        (self.day, self.hour) == (other.day, other.hour)
    }

    /// `<yyyymmdd>` directory name.
    pub fn day_dir(&self) -> Result<String, TapeError> {
        let (year, month, day) = civil_from_days(self.day)
            .map_err(|error| TapeError::Policy(format!("day {}: {error}", self.day)))?;
        Ok(format!("{year:04}{month:02}{day:02}"))
    }

    /// `<HH>-<seg:04>.arrows`.
    pub fn file_name(&self) -> String {
        format!(
            "{:02}-{:0width$}{SEGMENT_SUFFIX}",
            self.hour,
            self.seg,
            width = SEGMENT_DIGITS
        )
    }

    pub fn path(&self, root: &Path) -> Result<PathBuf, TapeError> {
        Ok(root.join(self.day_dir()?).join(self.file_name()))
    }
}

fn parse_day_dir(name: &str) -> Option<i64> {
    if name.len() != 8 || !name.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let year: i64 = name[..4].parse().ok()?;
    let month: u32 = name[4..6].parse().ok()?;
    let day: u32 = name[6..].parse().ok()?;
    crypto_domain::time::days_from_civil(year, month, day).ok()
}

fn parse_file_name(name: &str) -> Option<(u8, u16)> {
    let stem = name.strip_suffix(SEGMENT_SUFFIX)?;
    let (hour, seg) = stem.split_once('-')?;
    let valid = hour.len() == 2
        && seg.len() == SEGMENT_DIGITS
        && hour.bytes().chain(seg.bytes()).all(|b| b.is_ascii_digit());
    if !valid {
        return None;
    }
    let hour: u8 = hour
        .parse()
        .ok()
        .filter(|h| i64::from(*h) < HOURS_PER_DAY)?;
    Some((hour, seg.parse().ok()?))
}

/// Every segment under `root`, in segment order. Root entries other than day directories (the
/// lock file) are skipped; inside a day directory anything but a segment file is refused (an
/// unexpected file there would be read as nothing).
pub fn list_segments(root: &Path) -> Result<Vec<(SegmentId, PathBuf)>, TapeError> {
    let entries = match fs::read_dir(root) {
        Ok(entries) => entries,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(error) => return Err(TapeError::io(root)(error)),
    };
    let mut out = Vec::new();
    for entry in entries {
        let entry = entry.map_err(TapeError::io(root))?;
        let path = entry.path();
        let name = entry.file_name().to_string_lossy().into_owned();
        let Some(day) = parse_day_dir(&name) else {
            continue;
        };
        if !entry.file_type().map_err(TapeError::io(&path))?.is_dir() {
            continue;
        }
        for file in fs::read_dir(&path).map_err(TapeError::io(&path))? {
            let file = file.map_err(TapeError::io(&path))?;
            let file_path = file.path();
            let file_name = file.file_name().to_string_lossy().into_owned();
            let parsed = parse_file_name(&file_name)
                .filter(|_| file.file_type().is_ok_and(|kind| kind.is_file()));
            let Some((hour, seg)) = parsed else {
                return Err(TapeError::corrupt(
                    &file_path,
                    "unexpected entry in a Tape day directory",
                ));
            };
            out.push((SegmentId { day, hour, seg }, file_path));
        }
    }
    out.sort();
    Ok(out)
}
