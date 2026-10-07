//! `E_rt` line history with effective times (STRATEGY §6 MGMT-05 "S_close ratchet으로 생긴 새
//! E_rt는 다음 1m 경계의 ③부터 적용한다" · §9 EXEC-00 5 "원천이 복구되면 밀린 분을 순서대로 판정한다" ·
//! 6-5 "체결가는 재생과 같다"; T47). Pure. No IO.
//!
//! A minute is judged with the line in force **at that minute**, never with the line in force when
//! the judgement happens: a backlog minute recovered after a re-arm reads its historical line, so
//! the live judgement equals the replay's.
//!
//! Decisions (canon silent):
//! - A line with `effective_from = B` protects every minute closing at or after `B` (the runtime
//!   applies a pending `E_rt` with `effective_from ≤ decision_at` before step ③ of boundary B,
//!   which judges the minute closing at B — MGMT-05 "다음 1m 경계의 ③부터").
//! - History cannot be rewritten: a reported line whose `effective_from` does not come after the
//!   close of every minute already judged is refused (the judged minutes would change).
use crypto_domain::num::Ts;
use crypto_domain::shadow::StopLine;

mod snapshot;

/// One `E_rt` line and the instant it took effect.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StopLineAt {
    pub effective_from: Ts,
    pub line: StopLine,
}

/// Why a reported line history was refused.
#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum LineHistoryError {
    #[error("line version {version} takes effect before the previous line")]
    OutOfOrder { version: u64 },
    #[error("line version {version} takes effect after decision_at")]
    FromFuture { version: u64 },
    #[error(
        "line version {version} takes effect at {effective_from:?}, at or before the judged minute closing {judged_through:?}"
    )]
    Rewrite {
        version: u64,
        effective_from: Ts,
        judged_through: Ts,
    },
    #[error("line version {version} reported with another price")]
    Conflict { version: u64 },
}

/// Ordered `E_rt` lines of one campaign (strictly increasing versions).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StopLineHistory {
    entries: Vec<StopLineAt>,
}

impl StopLineHistory {
    pub fn new(initial: StopLineAt) -> StopLineHistory {
        StopLineHistory {
            entries: vec![initial],
        }
    }

    /// The latest line.
    pub fn current(&self) -> StopLineAt {
        // `entries` is never empty (built from `initial`, only appended).
        self.entries[self.entries.len() - 1]
    }

    pub fn entries(&self) -> &[StopLineAt] {
        &self.entries
    }

    /// The line protecting the minute that closes at `close` (module decisions); `None` before
    /// the first line.
    pub fn line_at(&self, close: Ts) -> Option<StopLine> {
        self.entries
            .iter()
            .rev()
            .find(|entry| entry.effective_from <= close)
            .map(|entry| entry.line)
    }

    /// Appends the reported lines newer than the current one; known versions must agree.
    pub fn merge(
        &mut self,
        reported: &[StopLineAt],
        judged_through: Option<Ts>,
        decision_at: Ts,
    ) -> Result<(), LineHistoryError> {
        for entry in reported {
            let version = entry.line.version;
            let current = self.current();
            if version <= current.line.version {
                let known = self
                    .entries
                    .iter()
                    .find(|known| known.line.version == version);
                if known.is_some_and(|known| known != entry) {
                    return Err(LineHistoryError::Conflict { version });
                }
                continue;
            }
            if entry.effective_from < current.effective_from {
                return Err(LineHistoryError::OutOfOrder { version });
            }
            if entry.effective_from > decision_at {
                return Err(LineHistoryError::FromFuture { version });
            }
            if let Some(judged_through) = judged_through
                && entry.effective_from <= judged_through
            {
                return Err(LineHistoryError::Rewrite {
                    version,
                    effective_from: entry.effective_from,
                    judged_through,
                });
            }
            self.entries.push(*entry);
        }
        Ok(())
    }
}
