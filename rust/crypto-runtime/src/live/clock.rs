//! Wall clock of the live ingest — the only place outside `perf` that reads it (ARCHITECTURE.md
//! §5-3 "wall clock = `crypto-runtime::live::clock`·`perf`에서만 읽는다"). Every other live module
//! takes instants from a [`WallClock`], so census and rollup behaviour is testable with a manual
//! clock and replay never depends on it.
use std::time::{SystemTime, UNIX_EPOCH};

use crypto_domain::num::Ts;

/// Source of `received_at` and of census evaluation instants.
pub trait WallClock: Send + Sync {
    /// Current UTC instant in epoch µs.
    fn read_now(&self) -> Ts;
}

/// The system clock. A clock before 1970 or beyond i64 µs reads as `Ts(0)` / `Ts(i64::MAX)`;
/// either lies outside `MARKET_DATA_EPOCH_WINDOW` and is refused where a frame time is checked.
#[derive(Debug, Clone, Copy, Default)]
pub struct SystemWallClock;

impl WallClock for SystemWallClock {
    fn read_now(&self) -> Ts {
        let micros = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|elapsed| i64::try_from(elapsed.as_micros()).unwrap_or(i64::MAX))
            .unwrap_or(0);
        Ts(micros)
    }
}
